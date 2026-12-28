using System.Diagnostics.CodeAnalysis;
using System.Text.RegularExpressions;
using System.Threading.Channels;
using Microsoft.AspNetCore.SignalR;
using Microsoft.Extensions.Caching.Hybrid;

namespace TradeWatch.Service;

/// <summary>The last reported price, timestamped independently of the daily chart.</summary>
public sealed record QuoteResponse(string Ticker, string Mic, string? Name, string? Exchange, string Currency,
    decimal Price, decimal? PrevClose, decimal? Change, decimal? ChangePct, DateTimeOffset AsOf, bool IsMarketOpen,
    DateTimeOffset CheckedAt);

/// <summary>One intraday candle with a Unix timestamp in seconds.</summary>
public sealed record MinuteCandle(long Time, double Open, double High, double Low, double Close, long Volume);

/// <summary>Minute candles for one trading session.</summary>
public sealed record IntradaySession(DateOnly SessionDate, MinuteCandle[] Candles, DateTimeOffset ClosesAt);

/// <summary>Whether the worker has tried to refresh stored daily bars, and the last day it stored.</summary>
public sealed record HistoryStatus(bool Checked, DateOnly? Through, string? Error);

/// <summary>Everything the worker knows about a watched ticker. Mic is null until the exchange is known.</summary>
public sealed record MarketSnapshot(string Ticker, string? Mic, QuoteResponse? Quote, IntradaySession? Intraday,
    HistoryStatus History, Research? Research, string? Error);

/// <summary>A requested ticker. A null Mic means the exchange should be detected.</summary>
internal sealed record QuoteInstrument(string Ticker, string? Mic)
{
    public static bool TryCreate(string? ticker, string? mic, [NotNullWhen(true)] out QuoteInstrument? instrument)
    {
        ticker = ticker?.ToUpperInvariant();
        mic = mic?.ToUpperInvariant();
        instrument = ticker is not null && Regex.IsMatch(ticker, @"\A[A-Z0-9][A-Z0-9.-]{0,23}\z")
            && (mic is null || Regex.IsMatch(mic, @"\A[A-Z0-9]{4}\z")) ? new(ticker, mic) : null;
        return instrument is not null;
    }
}

/// <summary>Reads the latest prices held by the background worker.</summary>
internal interface ILiveQuotes
{
    /// <summary>Returns a recently checked price, or null if nobody is watching the ticker.</summary>
    QuoteResponse? GetLatest(QuoteInstrument instrument);

    /// <summary>Returns the ticker's news, figures and agent positions, or null if they haven't loaded.</summary>
    Research? GetResearch(QuoteInstrument instrument);

    /// <summary>Returns the latest session's minute candles, or null if they haven't loaded.</summary>
    IntradaySession? GetIntraday(QuoteInstrument instrument);
}

/// <summary>Finds the dashboards watching a ticker.</summary>
internal interface ITickerWatchers
{
    /// <summary>Returns what a connection is watching, or null if it isn't watching anything.</summary>
    MarketSnapshot? GetWatched(string connectionId);

    /// <summary>Returns the connections watching a ticker.</summary>
    string[] GetConnections(string ticker);
}

internal sealed class QuotePoller(IHttpClientFactory clients, HybridCache cache, TickerResearch research,
    IHubContext<QuoteHub, IQuoteUpdates> hub, ILogger<QuotePoller> logger)
    : BackgroundService, ILiveQuotes, ITickerWatchers
{
    private sealed record MinuteSession(string Mic, string? Name, string? Exchange, DateOnly SessionDate,
        string Currency, decimal? PrevClose, MinuteCandle[] Candles);
    private sealed record StoredHistory(string Mic, DateOnly? Through);
    private sealed record MarketSession(DateOnly SessionDate, DateOnly CompletedSession, bool IsMarketOpen, bool IsSettled, DateTimeOffset ClosesAt);

    private sealed class Feed(QuoteInstrument instrument)
    {
        public QuoteInstrument Instrument { get; } = instrument;
        public MarketSnapshot Snapshot { get; set; } =
            new(instrument.Ticker, instrument.Mic, null, null, new(false, null, null), null, null);
        public DateTimeOffset NextDue { get; set; }
        public DateTimeOffset HistoryCheckedAt { get; set; }
        public DateTimeOffset ResearchDue { get; set; }
        /// <summary>The session whose closing candles are final, so Yahoo needn't be asked again.</summary>
        public DateOnly? FinalSession { get; set; }
    }

    private const int MaxIdleFeeds = 32;
    private static readonly TimeSpan Spacing = TimeSpan.FromSeconds(1);
    private static readonly TimeSpan PollInterval = TimeSpan.FromMinutes(1);
    private static readonly TimeSpan RetryInterval = TimeSpan.FromMinutes(5);
    private static readonly TimeSpan ResearchInterval = TimeSpan.FromMinutes(15);

    private readonly object gate = new();
    private readonly Channel<bool> changes = Channel.CreateBounded<bool>(1);
    private readonly Dictionary<string, QuoteInstrument> watchers = [];
    private readonly Dictionary<QuoteInstrument, Feed> feeds = [];

    public MarketSnapshot Watch(string connectionId, QuoteInstrument instrument)
    {
        lock (gate)
        {
            watchers[connectionId] = instrument;
            if (!feeds.TryGetValue(instrument, out var feed))
            {
                if (feeds.Count >= MaxIdleFeeds
                    && feeds.Keys.FirstOrDefault(key => !watchers.ContainsValue(key)) is { } idle)
                {
                    feeds.Remove(idle);
                }
                feeds[instrument] = feed = new(instrument);
            }
            else if (feed.Snapshot.Quote is null)
            {
                feed.NextDue = default;
            }
            changes.Writer.TryWrite(true);
            return feed.Snapshot;
        }
    }

    public void Unwatch(string connectionId)
    {
        lock (gate) watchers.Remove(connectionId);
    }

    public MarketSnapshot? GetWatched(string connectionId)
    {
        lock (gate) return watchers.TryGetValue(connectionId, out var instrument) ? feeds[instrument].Snapshot : null;
    }

    public string[] GetConnections(string ticker)
    {
        lock (gate) return watchers.Where(watcher => watcher.Value.Ticker == ticker).Select(watcher => watcher.Key).ToArray();
    }

    public (bool IsWatched, QuoteResponse? Quote) GetQuote(QuoteInstrument instrument)
    {
        lock (gate)
        {
            var snapshots = Watched(instrument).ToArray();
            var quote = snapshots.Select(snapshot => snapshot.Quote).OfType<QuoteResponse>().MaxBy(q => q.CheckedAt);
            return (snapshots.Length > 0,
                quote is not null && DateTimeOffset.UtcNow - quote.CheckedAt <= TimeSpan.FromMinutes(6) ? quote : null);
        }
    }

    public QuoteResponse? GetLatest(QuoteInstrument instrument) => GetQuote(instrument).Quote;

    public Research? GetResearch(QuoteInstrument instrument)
    {
        lock (gate) return Watched(instrument).Select(snapshot => snapshot.Research).OfType<Research>().MaxBy(found => found.CheckedAt);
    }

    public IntradaySession? GetIntraday(QuoteInstrument instrument)
    {
        lock (gate) return Watched(instrument).Where(snapshot => snapshot.Intraday is not null).MaxBy(snapshot => snapshot.Quote?.CheckedAt)?.Intraday;
    }

    /// <summary>Finds the snapshots of a ticker. Call it while holding the lock.</summary>
    private IEnumerable<MarketSnapshot> Watched(QuoteInstrument instrument) =>
        watchers.Values.Select(watched => feeds[watched].Snapshot).Where(snapshot => snapshot.Ticker == instrument.Ticker
            && (instrument.Mic is null || snapshot.Mic == instrument.Mic));

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        while (!stoppingToken.IsCancellationRequested)
        {
            changes.Reader.TryRead(out _);
            Feed[] due;
            lock (gate)
            {
                var now = DateTimeOffset.UtcNow;
                due = watchers.Values.Distinct().Select(watched => feeds[watched]).Where(feed => feed.NextDue <= now).ToArray();
            }
            if (due.Length > 0)
            {
                await RefreshAll(due, stoppingToken);
                await Task.Delay(Spacing, stoppingToken);
            }
            await WaitForWork(stoppingToken);
        }
    }

    private async Task WaitForWork(CancellationToken stoppingToken)
    {
        DateTimeOffset? next;
        lock (gate) next = watchers.Values.Select(watched => (DateTimeOffset?)feeds[watched].NextDue).Min();

        using var wait = CancellationTokenSource.CreateLinkedTokenSource(stoppingToken);
        if (next is { } dueAt)
        {
            var delay = dueAt - DateTimeOffset.UtcNow;
            if (delay <= TimeSpan.Zero) return;
            wait.CancelAfter(delay);
        }
        try
        {
            await changes.Reader.WaitToReadAsync(wait.Token);
        }
        catch (OperationCanceledException) when (!stoppingToken.IsCancellationRequested)
        {
            // The next refresh is due.
        }
    }

    private async Task RefreshAll(Feed[] due, CancellationToken stoppingToken)
    {
        using var client = clients.CreateClient(DataServiceHttp.ClientName);
        var (market, marketError) = await DataServiceHttp.TryAsync(
            () => client.SendAsync<MarketSession>(HttpMethod.Get, "internal/us-market-session", stoppingToken),
            "the US market session", logger, stoppingToken);

        foreach (var feed in due)
        {
            if (market is null)
            {
                await Publish(feed, feed.Snapshot with { Error = marketError });
            }
            else
            {
                await RefreshQuote(client, feed, market, stoppingToken);
                await RefreshHistory(client, feed, market, stoppingToken);
                await RefreshResearch(feed, stoppingToken);
            }
            lock (gate)
            {
                feed.NextDue = DateTimeOffset.UtcNow + (feed.Snapshot.Quote is null ? RetryInterval : PollInterval);
            }
        }
    }

    private async Task RefreshQuote(HttpClient client, Feed feed, MarketSession market, CancellationToken stoppingToken)
    {
        var snapshot = feed.Snapshot;
        if (!market.IsMarketOpen && feed.FinalSession == market.SessionDate)
        {
            await Publish(feed, snapshot with
            {
                Quote = snapshot.Quote! with { IsMarketOpen = false, CheckedAt = DateTimeOffset.UtcNow },
                Error = null,
            });
            return;
        }

        var (session, error) = await DataServiceHttp.TryAsync(
            () => client.SendAsync<MinuteSession>(HttpMethod.Get, Path("intraday", feed.Instrument), stoppingToken),
            feed.Instrument.Ticker, logger, stoppingToken);
        if (session is null || session.Candles.Length == 0)
        {
            // Keep the last good price; its own timestamp shows how old it is.
            await Publish(feed, snapshot with
            {
                Quote = snapshot.Quote is { } old ? old with { IsMarketOpen = market.IsMarketOpen } : null,
                Error = error ?? "Yahoo returned no candles.",
            });
            return;
        }

        var last = session.Candles[^1];
        var price = (decimal)last.Close;
        var previous = session.PrevClose is > 0 ? session.PrevClose : null;
        var change = price - previous;
        await Publish(feed, snapshot with
        {
            Mic = session.Mic,
            Quote = new(feed.Instrument.Ticker, session.Mic, session.Name, session.Exchange, session.Currency, price,
                previous, change, change / previous * 100, DateTimeOffset.FromUnixTimeSeconds(last.Time),
                market.IsMarketOpen, DateTimeOffset.UtcNow),
            Intraday = new(session.SessionDate, session.Candles, market.ClosesAt),
            Error = null,
        });
        feed.FinalSession = market.IsSettled ? market.SessionDate : null;
    }

    private async Task RefreshHistory(HttpClient client, Feed feed, MarketSession market, CancellationToken stoppingToken)
    {
        var now = DateTimeOffset.UtcNow;
        if (feed.Snapshot.History.Through >= market.CompletedSession || now - feed.HistoryCheckedAt < RetryInterval) return;
        feed.HistoryCheckedAt = now;

        var (stored, error) = await DataServiceHttp.TryAsync(
            () => client.SendAsync<StoredHistory>(HttpMethod.Post, Path("history", feed.Instrument), stoppingToken),
            $"{feed.Instrument.Ticker} daily history", logger, stoppingToken);
        if (stored?.Through is not null)
        {
            await cache.RemoveByTagAsync(CachedMarketData.Tag(feed.Instrument.Ticker, stored.Mic), stoppingToken);
        }
        else if (stored is not null)
        {
            error = "Daily history couldn't be updated. Showing the last stored bars.";
        }
        await Publish(feed, feed.Snapshot with
        {
            Mic = feed.Snapshot.Mic ?? stored?.Mic,
            History = new(true, stored?.Through ?? feed.Snapshot.History.Through, error),
        });
    }

    private async Task RefreshResearch(Feed feed, CancellationToken stoppingToken)
    {
        if (feed.Snapshot.Quote is not { } quote || DateTimeOffset.UtcNow < feed.ResearchDue) return;
        var result = await research.RefreshAsync(quote, feed.Snapshot.Research, stoppingToken);
        feed.ResearchDue = result.CheckedAt + (result.Error is null ? ResearchInterval : RetryInterval);
        await Publish(feed, feed.Snapshot with { Research = result });
    }

    private async Task Publish(Feed feed, MarketSnapshot snapshot)
    {
        string[] connections;
        lock (gate)
        {
            var changed = WithoutCheckTime(snapshot) != WithoutCheckTime(feed.Snapshot);
            feed.Snapshot = snapshot;
            if (!changed) return;
            connections = watchers.Where(watcher => watcher.Value == feed.Instrument).Select(watcher => watcher.Key).ToArray();
        }
        await hub.Clients.Clients(connections).SnapshotUpdated(snapshot);

        static MarketSnapshot WithoutCheckTime(MarketSnapshot value) =>
            value with { Quote = value.Quote is { } quote ? quote with { CheckedAt = default } : null };
    }

    private static string Path(string resource, QuoteInstrument instrument) =>
        $"internal/{resource}/{instrument.Ticker}" + (instrument.Mic is null ? "" : $"?mic={instrument.Mic}");
}
