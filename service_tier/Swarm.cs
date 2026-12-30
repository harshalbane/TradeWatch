using Microsoft.Agents.AI.Workflows;

namespace TradeWatch.Service;

/// <summary>
/// One made-up investor. OpenTo is the kind of point that sways them. Position is "owns", "none" or "short". Activity is "often", "sometimes" or "rarely".
/// Stance is "bullish", "bearish" or "neutral", or null until they first react.
/// </summary>
public sealed record SwarmInvestor(int Id, string Name, string Kind, string Background, string OpenTo, string Position, string Activity,
    string? FirstStance, string? Stance);

/// <summary>One simulated post. Convinced lists the investors who said this post changed their stance.</summary>
public sealed record SwarmPost(int Id, int Investor, int Round, string Text, int? ReplyTo, int Likes, int[] Convinced);

/// <summary>Everyone's stance after a round. Problem says what went wrong, if anything did.</summary>
public sealed record SwarmRound(int Number, int Active, int Bullish, int Bearish, int Neutral, string? Problem);

/// <summary>One crowd simulation. Status is "running", "done" or "failed".</summary>
public sealed record SwarmRun(string Ticker, string Status, decimal Price, DateTimeOffset StartedAt, DateTimeOffset? FinishedAt,
    int TotalRounds, SwarmInvestor[] Investors, SwarmPost[] Posts, SwarmRound[] Rounds, string? Error) : IBackgroundRun;

/// <summary>
/// Simulates a small crowd of made-up investors discussing a ticker. It is a Microsoft Agent Framework workflow:
/// <code>
/// casting -> feed -> group 1..4 (at the same time) -> feed -> ... until the last round
/// </code>
/// Only the feed step changes the discussion, so the groups never touch shared data.
/// </summary>
internal sealed class Swarm(TickerBriefing briefing, ICrowdSource crowd, AgentModel model, ILogger<Swarm> logger, Random? random = null)
{
    public const int People = 20;
    public const int Groups = 4;
    public const int Rounds = 3;

    public async Task<SwarmRun> RunAsync(QuoteInstrument instrument, SwarmRun run, IRunProgress<SwarmRun> progress,
        CancellationToken cancellationToken)
    {
        if (!model.IsConfigured) return Finish(run, AgentModel.NotConfigured);

        await progress.LogAsync(null, "info", $"Crowd simulation on {instrument.Ticker} at {run.Price:0.00} with {model.Name}");
        var facts = await briefing.DescribeAsync(instrument, cancellationToken, includeRuleVotes: false)
            + "\n" + await DescribeRealPosts(instrument, progress, cancellationToken);
        await progress.LogAsync(null, "prompt", $"Facts given to every group:\n\n{facts.Trim()}");

        var workflow = Build(instrument.Ticker, facts, run, progress);
        // Leaving this method disposes the stream, which also stops any groups that are still waiting for the AI.
        await using var stream = await InProcessExecution.RunStreamingAsync(workflow, instrument.Ticker, cancellationToken: cancellationToken);
        await foreach (var update in stream.WatchStreamAsync(cancellationToken))
        {
            switch (update)
            {
                case SwarmUpdated { Run: var latest }:
                    run = latest;
                    await progress.ReportAsync(run);
                    break;
                case WorkflowOutputEvent { Data: SwarmRun finished }:
                    return Finish(finished, finished.Error);
                case WorkflowErrorEvent { Exception: { } exception }:
                    throw new InvalidOperationException("The crowd simulation failed.", exception);
            }
        }
        cancellationToken.ThrowIfCancellationRequested();
        throw new InvalidOperationException("The crowd simulation ended without a result.");
    }

    private Workflow Build(string ticker, string facts, SwarmRun run, IRunLog log)
    {
        var casting = new CastingStep(model, facts, log);
        var feed = new FeedStep(run, random ?? Random.Shared, log);
        ExecutorBinding[] groups = [.. Enumerable.Range(0, Groups).Select(index => new GroupStep(index, ticker, facts, model, log))];
        return new WorkflowBuilder(casting)
            .AddEdge(casting, feed)
            .AddFanOutEdge(feed, groups)
            .AddFanInBarrierEdge(groups, feed)
            .WithOutputFrom(feed)
            .Build();
    }

    private async Task<string> DescribeRealPosts(QuoteInstrument instrument, IRunLog log, CancellationToken cancellationToken)
    {
        try
        {
            var now = DateTimeOffset.UtcNow;
            var (mood, posts) = Crowd.Filter(await crowd.GetPostsAsync(instrument.Ticker, cancellationToken), now);
            await log.LogAsync(null, "info", $"StockTwits: using {Math.Min(posts.Length, MaxRealPosts)} of {posts.Length} usable posts as a starting point");
            return Crowd.Describe(mood, posts[..Math.Min(posts.Length, MaxRealPosts)], now);
        }
        catch (Exception ex) when (ex is HttpRequestException or System.Text.Json.JsonException
            || ex is OperationCanceledException && !cancellationToken.IsCancellationRequested)
        {
            logger.LogWarning("StockTwits could not be read for {Ticker}: {Reason}", instrument.Ticker, ex.Message);
            await log.LogAsync(null, "error", "StockTwits couldn't be read, so the crowd starts from the news and prices only");
            return "StockTwits: unavailable.";
        }
    }

    private const int MaxRealPosts = 25;

    private static SwarmRun Finish(SwarmRun run, string? error) =>
        run with { Status = error is null ? "done" : "failed", FinishedAt = DateTimeOffset.UtcNow, Error = error };
}
