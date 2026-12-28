using System.Threading.Channels;
using Microsoft.AspNetCore.SignalR;

namespace TradeWatch.Service;

/// <summary>One AI job for a ticker. Status is "running", "done" or "failed".</summary>
internal interface IBackgroundRun
{
    string Ticker { get; }
    string Status { get; }
    DateTimeOffset StartedAt { get; }
}

/// <summary>
/// Queues one kind of AI job and runs them one at a time, so a run survives a page refresh. Remembers the last run and
/// debug log of each ticker until the service restarts.
/// </summary>
internal abstract class BackgroundRuns<TRun>(string source, ITickerWatchers watchers, IHubContext<QuoteHub, IQuoteUpdates> hub,
    ILogger logger) : BackgroundService where TRun : class, IBackgroundRun
{
    private const int MaxWaiting = 4;
    private const int MaxRemembered = 32;
    private static readonly TimeSpan RunTimeout = TimeSpan.FromMinutes(4);

    private readonly object gate = new();
    private readonly Dictionary<string, TRun> runs = [];
    private readonly Dictionary<string, List<AgentLogEntry>> logs = [];
    private readonly Channel<Func<IRunProgress<TRun>, CancellationToken, Task<TRun>>> queue =
        Channel.CreateBounded<Func<IRunProgress<TRun>, CancellationToken, Task<TRun>>>(MaxWaiting);
    private readonly Queue<TRun> waiting = [];

    protected abstract TRun Fail(TRun run, string error);
    protected abstract Task SendAsync(IQuoteUpdates clients, TRun run);

    public TRun? Get(string ticker)
    {
        lock (gate) return runs.GetValueOrDefault(ticker);
    }

    /// <summary>Returns the debug log of the ticker's last run.</summary>
    public AgentLogEntry[] GetLog(string ticker)
    {
        lock (gate) return logs.TryGetValue(ticker, out var log) ? [.. log] : [];
    }

    /// <summary>Queues a run, or returns the one in progress. Returns null when too many are waiting.</summary>
    protected TRun? Enqueue(TRun run, Func<IRunProgress<TRun>, CancellationToken, Task<TRun>> work)
    {
        lock (gate)
        {
            if (runs.TryGetValue(run.Ticker, out var current) && current.Status == "running") return current;
            if (!queue.Writer.TryWrite(work)) return null;
            waiting.Enqueue(run);
            if (runs.Count >= MaxRemembered && !runs.ContainsKey(run.Ticker))
            {
                var oldest = runs.Values.Where(old => old.Status != "running").MinBy(old => old.StartedAt)!.Ticker;
                runs.Remove(oldest);
                logs.Remove(oldest);
            }
            runs[run.Ticker] = run;
            logs[run.Ticker] = [];
        }
        return run;
    }

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        await foreach (var work in queue.Reader.ReadAllAsync(stoppingToken))
        {
            TRun run;
            lock (gate) run = waiting.Dequeue();
            await Report(await Run(run, work, stoppingToken));
        }
    }

    private async Task<TRun> Run(TRun run, Func<IRunProgress<TRun>, CancellationToken, Task<TRun>> work, CancellationToken stoppingToken)
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(stoppingToken);
        timeout.CancelAfter(RunTimeout);
        try
        {
            return await work(new Progress(this, run), timeout.Token);
        }
        catch (Exception ex) when (!stoppingToken.IsCancellationRequested)
        {
            // Without this, one unexpected failure would stop every later run.
            logger.LogError(ex, "The {Source} run for {Ticker} failed.", source, run.Ticker);
            var error = ex is OperationCanceledException ? "The AI took too long." : "The run stopped unexpectedly.";
            await Log(run, null, "error", error);
            return Fail(Get(run.Ticker) ?? run, error);
        }
    }

    private async Task Report(TRun run)
    {
        lock (gate) runs[run.Ticker] = run;
        await SendAsync(hub.Clients.Clients(watchers.GetConnections(run.Ticker)), run);
    }

    private async Task Log(TRun run, string? agent, string kind, string text)
    {
        AgentLogEntry entry;
        lock (gate)
        {
            var log = logs[run.Ticker];
            log.Add(entry = new(source, log.Count, run.StartedAt, DateTimeOffset.UtcNow, agent, kind, text));
        }
        await hub.Clients.Clients(watchers.GetConnections(run.Ticker)).AgentLogAdded(entry);
    }

    private sealed class Progress(BackgroundRuns<TRun> owner, TRun run) : IRunProgress<TRun>
    {
        public Task ReportAsync(TRun latest) => owner.Report(latest);
        public Task LogAsync(string? agent, string kind, string text) => owner.Log(run, agent, kind, text);
    }
}
