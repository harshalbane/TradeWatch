using Microsoft.AspNetCore.SignalR;

namespace TradeWatch.Service;

/// <summary>Live market events sent to connected dashboard clients.</summary>
public interface IQuoteUpdates
{
    /// <summary>Reports the latest state of the ticker this connection is watching.</summary>
    Task SnapshotUpdated(MarketSnapshot snapshot);
    /// <summary>Reports progress or the result of an AI agent run for the watched ticker.</summary>
    Task AgentRunUpdated(AgentRun run);
    /// <summary>Reports progress or the result of a day trader run for the watched ticker.</summary>
    Task DayTraderUpdated(DayTraderRun run);
    /// <summary>Reports progress or the result of a crowd simulation for the watched ticker.</summary>
    Task SwarmUpdated(SwarmRun run);
    /// <summary>Adds a line to the debug log of one of the watched ticker's AI runs.</summary>
    Task AgentLogAdded(AgentLogEntry entry);
}

internal sealed class QuoteHub(QuotePoller poller, AgentRuns runs, DayTraderRuns dayTrader, SwarmRuns swarm) : Hub<IQuoteUpdates>
{
    /// <summary>Watches one ticker per connection. The background worker does the fetching.</summary>
    public MarketSnapshot Watch(string ticker, string? mic) =>
        QuoteInstrument.TryCreate(ticker, mic, out var instrument)
            ? poller.Watch(Context.ConnectionId, instrument)
            : throw new HubException("Invalid ticker or exchange.");

    /// <summary>Returns the last AI agent run for the watched ticker, if there is one.</summary>
    public AgentRun? GetAgentRun() =>
        poller.GetWatched(Context.ConnectionId) is { } watched ? runs.Get(watched.Ticker) : null;

    /// <summary>Returns the last day trader run for the watched ticker, if there is one.</summary>
    public DayTraderRun? GetDayTraderRun() =>
        poller.GetWatched(Context.ConnectionId) is { } watched ? dayTrader.Get(watched.Ticker) : null;

    /// <summary>Returns the last crowd simulation for the watched ticker, if there is one.</summary>
    public SwarmRun? GetSwarmRun() =>
        poller.GetWatched(Context.ConnectionId) is { } watched ? swarm.Get(watched.Ticker) : null;

    /// <summary>Returns the debug logs of the watched ticker's last AI runs.</summary>
    public AgentLogEntry[] GetAgentLog() =>
        poller.GetWatched(Context.ConnectionId) is { } watched ? [.. runs.GetLog(watched.Ticker), .. dayTrader.GetLog(watched.Ticker), .. swarm.GetLog(watched.Ticker)] : [];

    /// <summary>Starts the AI agents on the watched ticker, or joins the run already in progress.</summary>
    public AgentRun RunAgents() => runs.Start(WatchedQuote()) ?? throw new HubException(QueueFull);

    /// <summary>Starts the day trader on the watched ticker. The pasted posts are optional and aren't saved.</summary>
    public DayTraderRun RunDayTrader(string? pastedPosts)
    {
        if (pastedPosts?.Length > DayTrader.MaxPastedLength)
        {
            throw new HubException($"Paste at most {DayTrader.MaxPastedLength} characters.");
        }
        return dayTrader.Start(WatchedQuote(), pastedPosts) ?? throw new HubException(QueueFull);
    }

    /// <summary>Starts the crowd simulation on the watched ticker, or joins the run already in progress.</summary>
    public SwarmRun RunSwarm() => swarm.Start(WatchedQuote()) ?? throw new HubException(QueueFull);

    private const string QueueFull = "Too many runs are waiting. Try again in a minute.";

    private QuoteResponse WatchedQuote() => poller.GetWatched(Context.ConnectionId)?.Quote
        ?? throw new HubException("Wait for the price to load, then try again.");

    public override Task OnDisconnectedAsync(Exception? exception)
    {
        poller.Unwatch(Context.ConnectionId);
        return base.OnDisconnectedAsync(exception);
    }
}
