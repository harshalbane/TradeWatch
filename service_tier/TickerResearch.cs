namespace TradeWatch.Service;

/// <summary>One news story. Sentiment is empty when the source doesn't provide it.</summary>
public sealed record Article(string Title, string Summary, string Source, string Url, DateTimeOffset? PublishedAt, string Sentiment);

/// <summary>Company figures from Yahoo, and technical levels from a year of stored daily bars.</summary>
public sealed record CompanyStats(string? Sector, string? Industry, double? MarketCap, double? Pe, double? ForwardPe,
    double? Eps, double? Beta, double? DividendYield, double? Volume, double? AverageVolume, double? Sma20, double? Sma50,
    double? Sma200, double? Atr14, double? Week52High, double? Week52Low);

/// <summary>One agent's view. Stance is "bullish", "bearish" or "neutral".</summary>
public sealed record AgentPosition(string Name, string Horizon, string Profile, string Stance, int Confidence,
    string Reason, string Playbook);

/// <summary>All agents' views. Source is "local" for the rule-based personas or "mirofish" for the simulation.</summary>
public sealed record AgentBoard(string Source, string Consensus, int Confidence, int Bullish, int Bearish, int Neutral,
    string Guidance, AgentPosition[] Agents);

/// <summary>Slower-moving context for a ticker. A part is null until it has loaded once.</summary>
public sealed record Research(CompanyStats? Stats, Article[]? News, AgentBoard? Agents, DateTimeOffset CheckedAt, string? Error);

/// <summary>What agents are told about a ticker before they take a position.</summary>
internal sealed record AgentRequest(decimal Price, decimal? ChangePct, CompanyStats? Stats, Article[] News);

/// <summary>Produces agent positions. MiroFish can replace the rule-based source behind this interface.</summary>
internal interface IAgentSource
{
    Task<AgentBoard> GetAsync(string ticker, string mic, AgentRequest request, CancellationToken cancellationToken);
}

/// <summary>The existing Python personas, scored by fixed rules rather than AI.</summary>
internal sealed class LocalAgents(IHttpClientFactory clients) : IAgentSource
{
    public async Task<AgentBoard> GetAsync(string ticker, string mic, AgentRequest request, CancellationToken cancellationToken)
    {
        using var client = clients.CreateClient(DataServiceHttp.ClientName);
        return await client.SendAsync<AgentBoard>(HttpMethod.Post, $"internal/agents/{ticker}?mic={mic}", cancellationToken, request);
    }
}

/// <summary>Gathers news and company figures together, then asks the agents what they make of them.</summary>
internal sealed class TickerResearch(IHttpClientFactory clients, IAgentSource agents, ILogger<TickerResearch> logger)
{
    public async Task<Research> RefreshAsync(QuoteResponse quote, Research? previous, CancellationToken cancellationToken)
    {
        var (ticker, mic) = (quote.Ticker, quote.Mic);
        using var client = clients.CreateClient(DataServiceHttp.ClientName);
        var statsTask = DataServiceHttp.TryAsync(
            () => client.SendAsync<CompanyStats>(HttpMethod.Get, $"internal/stats/{ticker}?mic={mic}", cancellationToken),
            $"{ticker} company figures", logger, cancellationToken);
        var newsTask = DataServiceHttp.TryAsync(
            () => client.SendAsync<Article[]>(HttpMethod.Get,
                $"internal/news/{ticker}?company={Uri.EscapeDataString(quote.Name ?? "")}", cancellationToken),
            $"{ticker} news", logger, cancellationToken);
        await Task.WhenAll(statsTask, newsTask);

        // Older figures and headlines are still useful, so a failed refresh keeps them.
        var (stats, statsError) = await statsTask;
        var (news, newsError) = await newsTask;
        stats ??= previous?.Stats;
        news ??= previous?.News;

        var (board, agentsError) = await DataServiceHttp.TryAsync(
            () => agents.GetAsync(ticker, mic, new(quote.Price, quote.ChangePct, stats, news ?? []), cancellationToken),
            $"{ticker} agent positions", logger, cancellationToken);
        return new(stats, news, board ?? previous?.Agents, DateTimeOffset.UtcNow, statsError ?? newsError ?? agentsError);
    }
}
