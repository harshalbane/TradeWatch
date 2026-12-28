using System.Globalization;
using System.Text;
using System.Text.Json;

namespace TradeWatch.Service;

/// <summary>Describes a ticker for AI prompts, using only data the service already holds.</summary>
internal sealed class TickerBriefing(IMarketData data, ILiveQuotes quotes, ILogger<TickerBriefing> logger)
{
    private const int MaxHeadlines = 10;

    /// <summary>Summarizes the ticker for an AI prompt. The rule-based votes can be left out so they don't sway other agents.</summary>
    public async Task<string> DescribeAsync(QuoteInstrument instrument, CancellationToken cancellationToken,
        bool includeRuleVotes = true)
    {
        var text = new StringBuilder()
            .AppendLine(CultureInfo.InvariantCulture, $"Now: {DateTimeOffset.UtcNow:yyyy-MM-dd HH:mm} UTC")
            .AppendLine($"Ticker: {instrument.Ticker}");
        if (quotes.GetLatest(instrument) is { } quote)
        {
            text.AppendLine($"Company: {quote.Name ?? "unknown"}, listed on {quote.Exchange ?? quote.Mic}")
                .AppendLine(CultureInfo.InvariantCulture,
                    $"Latest reported price: {quote.Price:F2} {quote.Currency} at {quote.AsOf:yyyy-MM-dd HH:mm} UTC. The market is {(quote.IsMarketOpen ? "open" : "closed")}.");
            if (quote.ChangePct is { } change)
            {
                text.AppendLine(CultureInfo.InvariantCulture, $"Previous close: {quote.PrevClose:F2}, change {change:F2}%");
            }
        }
        else
        {
            text.AppendLine("Latest price: unavailable right now.");
        }
        var research = quotes.GetResearch(instrument);
        DescribeResearch(text, research, includeRuleVotes);
        text.AppendLine().AppendLine(await DescribeSignalsAsync(instrument, "3mo", cancellationToken));
        if (quotes.GetLatest(instrument) is { } latest && research?.Stats is { } levels)
        {
            // This goes last: earlier in the prompt, models trusted older closes quoted by the signals instead.
            text.AppendLine().AppendLine(CompareToLevels((double)latest.Price, levels));
        }
        return text.ToString();
    }

    /// <summary>Compares the price in code, because small AI models often get number comparisons wrong.</summary>
    private static string CompareToLevels(double price, CompanyStats stats)
    {
        (string Name, double? Value)[] levels =
        [
            ("SMA20", stats.Sma20), ("SMA50", stats.Sma50), ("SMA200", stats.Sma200),
            ("52-week high", stats.Week52High), ("52-week low", stats.Week52Low),
        ];
        return string.Create(CultureInfo.InvariantCulture, $"Where the price is now: {price:0.00} is ") + string.Join(", ", levels.Where(level => level.Value > 0).Select(level =>
        {
            var gap = (price - level.Value!.Value) / level.Value.Value * 100;
            return string.Create(CultureInfo.InvariantCulture,
                $"{Math.Abs(gap):0.0}% {(gap >= 0 ? "above" : "below")} {level.Name} ({level.Value:0.00})");
        })) + ". This is calculated from the latest price and overrides any signal that disagrees.";
    }

    private static void DescribeResearch(StringBuilder text, Research? research, bool includeRuleVotes)
    {
        if (research?.Stats is { } stats)
        {
            (string Name, double? Value)[] figures =
            [
                ("market cap", stats.MarketCap), ("P/E", stats.Pe), ("forward P/E", stats.ForwardPe), ("EPS", stats.Eps),
                ("beta", stats.Beta), ("dividend yield %", stats.DividendYield), ("last full day's volume", stats.Volume),
                ("average volume", stats.AverageVolume), ("SMA20", stats.Sma20), ("SMA50", stats.Sma50),
                ("SMA200", stats.Sma200), ("ATR14", stats.Atr14), ("52-week high", stats.Week52High), ("52-week low", stats.Week52Low),
            ];
            text.AppendLine().AppendLine($"Company: {stats.Sector ?? "unknown sector"}, {stats.Industry ?? "unknown industry"}")
                .AppendLine(string.Join(", ", figures.Where(figure => figure.Value is not null).Select(figure =>
                    string.Create(CultureInfo.InvariantCulture, $"{figure.Name} {figure.Value:0.##}"))));
        }
        text.AppendLine().AppendLine("Recent headlines:");
        if (research?.News is not { Length: > 0 } news)
        {
            text.AppendLine(research?.News is null ? "unavailable right now" : "none found");
        }
        else
        {
            foreach (var article in news.Take(MaxHeadlines))
            {
                text.AppendLine(CultureInfo.InvariantCulture, $"- {article.PublishedAt?.UtcDateTime:yyyy-MM-dd HH:mm} UTC, {article.Source}: {article.Title}");
            }
        }
        if (includeRuleVotes && research?.Agents is { } board)
        {
            text.AppendLine().AppendLine($"Rule-based agent positions: {board.Consensus} overall, {board.Bullish} bullish, {board.Bearish} bearish, {board.Neutral} neutral");
        }
    }

    public Task<string> DescribeHistoryAsync(QuoteInstrument instrument, string period, CancellationToken cancellationToken) =>
        Load(instrument, period, async mic =>
            BarSummary.Describe(await data.GetBarsAsync(instrument.Ticker, mic, period, cancellationToken)), cancellationToken);

    /// <summary>Gives the change, high and low over several periods without listing every candle.</summary>
    public async Task<string> DescribeRangesAsync(QuoteInstrument instrument, CancellationToken cancellationToken)
    {
        var text = new StringBuilder("Price ranges from completed daily candles:").AppendLine();
        foreach (var period in new[] { "1mo", "3mo", "1y" })
        {
            text.AppendLine($"{period}: " + await Load(instrument, period, async mic =>
                BarSummary.Summarize(await data.GetBarsAsync(instrument.Ticker, mic, period, cancellationToken)), cancellationToken));
        }
        return text.ToString();
    }

    public Task<string> DescribeSignalsAsync(QuoteInstrument instrument, string period, CancellationToken cancellationToken) =>
        Load(instrument, period, async mic =>
        {
            var result = await data.GetSignalsAsync(instrument.Ticker, mic, period, cancellationToken);
            var lines = result.Signals.Select(signal =>
                $"- {signal.Type} ({signal.Bullish switch { true => "bullish", false => "bearish", null => "neutral" }}): {signal.Value}");
            return string.Create(CultureInfo.InvariantCulture,
                $"Signals from {period} of completed daily candles. They compare against the last completed close, {result.CurrentPrice:F2}, so any signal that mentions it may no longer hold at the latest price:\n")
                + (result.Signals.Length == 0 ? "none" : string.Join('\n', lines));
        }, cancellationToken);

    private async Task<string> Load(QuoteInstrument instrument, string period, Func<string, Task<string>> load,
        CancellationToken cancellationToken)
    {
        if (period is not ("1mo" or "3mo" or "6mo" or "1y")) return "The period must be 1mo, 3mo, 6mo or 1y.";
        if (instrument.Mic is not { } mic) return "Daily data is unavailable because the exchange isn't known yet.";
        try
        {
            return await load(mic);
        }
        catch (Exception ex) when (ex is HttpRequestException or JsonException
            || ex is OperationCanceledException && !cancellationToken.IsCancellationRequested)
        {
            logger.LogWarning("Chat could not load {Period} data for {Ticker}: {Reason}", period, instrument.Ticker, ex.Message);
            return $"Daily data for {period} is unavailable.";
        }
    }
}
