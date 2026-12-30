using Microsoft.AspNetCore.SignalR;

namespace TradeWatch.Service;

/// <summary>Runs AI agent teams in the background.</summary>
internal sealed class AgentRuns(IServiceScopeFactory scopes, ITickerWatchers watchers, IHubContext<QuoteHub, IQuoteUpdates> hub,
    ILogger<AgentRuns> logger) : BackgroundRuns<AgentRun>("debate", watchers, hub, logger)
{
    public AgentRun? Start(QuoteResponse quote)
    {
        var run = new AgentRun(quote.Ticker, "debate", "running", 0, quote.Price, DateTimeOffset.UtcNow, null, null, [], null);
        return Enqueue(run, async (progress, cancellationToken) =>
        {
            await using var scope = scopes.CreateAsyncScope();
            return await scope.ServiceProvider.GetRequiredService<IAgentTeam>()
                .RunAsync(new(quote.Ticker, quote.Mic), run, progress, cancellationToken);
        });
    }

    protected override AgentRun Fail(AgentRun run, string error) =>
        run with { Status = "failed", FinishedAt = DateTimeOffset.UtcNow, Error = error };

    protected override Task SendAsync(IQuoteUpdates clients, AgentRun run) => clients.AgentRunUpdated(run);
}

/// <summary>Runs the day trader in the background.</summary>
internal sealed class DayTraderRuns(IServiceScopeFactory scopes, ITickerWatchers watchers, IHubContext<QuoteHub, IQuoteUpdates> hub,
    ILogger<DayTraderRuns> logger) : BackgroundRuns<DayTraderRun>("daytrader", watchers, hub, logger)
{
    public DayTraderRun? Start(QuoteResponse quote, string? pastedPosts)
    {
        var run = new DayTraderRun(quote.Ticker, "running", quote.Price, quote.IsMarketOpen, DateTimeOffset.UtcNow, null, null,
            !string.IsNullOrWhiteSpace(pastedPosts), null, null);
        return Enqueue(run, async (progress, cancellationToken) =>
        {
            await using var scope = scopes.CreateAsyncScope();
            return await scope.ServiceProvider.GetRequiredService<DayTrader>()
                .RunAsync(new(quote.Ticker, quote.Mic), run, pastedPosts, progress, cancellationToken);
        });
    }

    protected override DayTraderRun Fail(DayTraderRun run, string error) =>
        run with { Status = "failed", FinishedAt = DateTimeOffset.UtcNow, Error = error };

    protected override Task SendAsync(IQuoteUpdates clients, DayTraderRun run) => clients.DayTraderUpdated(run);
}

/// <summary>Runs the crowd simulation in the background.</summary>
internal sealed class SwarmRuns(IServiceScopeFactory scopes, ITickerWatchers watchers, IHubContext<QuoteHub, IQuoteUpdates> hub,
    ILogger<SwarmRuns> logger) : BackgroundRuns<SwarmRun>("swarm", watchers, hub, logger)
{
    public SwarmRun? Start(QuoteResponse quote)
    {
        var run = new SwarmRun(quote.Ticker, "running", quote.Price, DateTimeOffset.UtcNow, null, Swarm.Rounds, [], [], [], null);
        return Enqueue(run, async (progress, cancellationToken) =>
        {
            await using var scope = scopes.CreateAsyncScope();
            return await scope.ServiceProvider.GetRequiredService<Swarm>()
                .RunAsync(new(quote.Ticker, quote.Mic), run, progress, cancellationToken);
        });
    }

    protected override SwarmRun Fail(SwarmRun run, string error) =>
        run with { Status = "failed", FinishedAt = DateTimeOffset.UtcNow, Error = error };

    protected override Task SendAsync(IQuoteUpdates clients, SwarmRun run) => clients.SwarmUpdated(run);
}
