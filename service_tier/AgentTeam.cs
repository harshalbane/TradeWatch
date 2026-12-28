namespace TradeWatch.Service;

/// <summary>
/// One AI agent's position. Stance is "bullish", "bearish" or "neutral", or null if it never gave a valid answer.
/// FirstStance is what it thought before hearing the others.
/// </summary>
public sealed record AiAgent(string Name, string Style, string? Stance, string? Reason,
    string? FirstStance, string? Error);

/// <summary>
/// One run of an AI agent team. Status is "running", "done" or "failed". Round is 0 while waiting to start.
/// Consensus is a stance held by more than half of the valid votes, "split", or null without enough votes.
/// </summary>
public sealed record AgentRun(string Ticker, string Source, string Status, int Round, decimal Price,
    DateTimeOffset StartedAt, DateTimeOffset? FinishedAt, string? Consensus, AiAgent[] Agents, string? Error) : IBackgroundRun;

/// <summary>
/// One line of a run's debug log. Source is "debate" or "daytrader". Run is the run's start time. Agent is who wrote the line, or null for the run as a whole.
/// Kind is "info", "posts", "prompt", "thinking", "answer" or "error".
/// </summary>
public sealed record AgentLogEntry(string Source, int Id, DateTimeOffset Run, DateTimeOffset At, string? Agent, string Kind, string Text);

/// <summary>Receives a run's debug log.</summary>
internal interface IRunLog
{
    Task LogAsync(string? agent, string kind, string text);
}

/// <summary>Receives a run's progress and debug log.</summary>
internal interface IRunProgress<in TRun> : IRunLog
{
    Task ReportAsync(TRun run);
}

/// <summary>A team of AI agents that takes a while to reach its positions. MiroFish can be added as another team.</summary>
internal interface IAgentTeam
{
    /// <summary>Runs the team and reports each step. The returned run is finished.</summary>
    Task<AgentRun> RunAsync(QuoteInstrument instrument, AgentRun run, IRunProgress<AgentRun> progress,
        CancellationToken cancellationToken);
}
