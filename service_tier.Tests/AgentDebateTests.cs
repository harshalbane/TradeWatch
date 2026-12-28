using Microsoft.AspNetCore.SignalR;
using Microsoft.Extensions.AI;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Logging.Abstractions;

namespace TradeWatch.Service.Tests;

public class AgentDebateTests
{
    private static readonly QuoteInstrument Instrument = new("ABC", "XNYS");

    [Fact]
    public async Task AgentsHearEachOtherAndCanChangeTheirMinds()
    {
        var model = new FakeModel(messages => (Name(messages), IsDebate(messages)) switch
        {
            ("Risk", false) => Answer("bearish", 60, "Resistance is close."),
            ("Risk", true) => Answer("bullish", 55, "Trend answered my concern."),
            ("Contrarian", _) => Answer("bearish", 70, "Everyone is bullish."),
            _ => Answer("bullish", 80, "Price is above SMA50."),
        });

        var (run, steps) = await Run(model);

        Assert.Equal(("done", "bullish", 2), (run.Status, run.Consensus, run.Round));
        var risk = run.Agents.Single(agent => agent.Name == "Risk");
        Assert.Equal(("bullish", "bearish"), (risk.Stance, risk.FirstStance));
        var debate = model.Requests.First(messages => Name(messages) == "Risk" && IsDebate(messages))[1].Text;
        Assert.Contains("- Trend is bullish (80%): Price is above SMA50.", debate);
        Assert.DoesNotContain("- Risk is", debate);
        Assert.Equal(12, model.Requests.Count);
        Assert.Contains(steps, step => step is { Round: 1, Status: "running" } && step.Agents.Count(a => a.Stance is null) == 5);
    }

    [Fact]
    public async Task UnreadableAnswersAreFailuresNotVotes()
    {
        var model = new FakeModel(messages => Name(messages) switch
        {
            "Trend" => Answer("BULLISH, though bears are fighting", 80, "x"),
            "Value" => Answer("bullish", 900, "x"),
            "News" => [new(ChatRole.Assistant, "I like it, 90 percent!")],
            _ => Answer("Neutral", 50, "Mixed evidence."),
        });

        var (run, _) = await Run(model);

        Assert.Equal(("done", "neutral"), (run.Status, run.Consensus));
        Assert.Equal(["Trend", "Value", "News"], run.Agents.Where(agent => agent.Error is not null).Select(agent => agent.Name));
        Assert.All(run.Agents.Where(agent => agent.Error is not null), agent => Assert.Null(agent.Stance));
        Assert.Equal(6, model.Requests.Count);
    }

    [Fact]
    public async Task FailsOpenlyWhenTooFewAgentsAnswer()
    {
        var model = new FakeModel(messages => Name(messages) is "Trend" or "Value"
            ? Answer("bullish", 80, "Good.") : throw new HttpRequestException("secret"));

        var (run, _) = await Run(model);

        Assert.Equal(("failed", null, "The AI provider isn't reachable."), (run.Status, run.Consensus, run.Error));
    }

    [Fact]
    public async Task KeepsTheFirstViewAndSaysSoWhenRoundTwoFails()
    {
        var model = new FakeModel(messages => (Name(messages), IsDebate(messages)) switch
        {
            ("Trend", true) => [new(ChatRole.Assistant, "not json")],
            ("Trend" or "Value" or "News", _) => Answer("bullish", 80, "Good."),
            _ => Answer("bearish", 80, "Bad."),
        });

        var (run, _) = await Run(model);

        Assert.Equal("split", run.Consensus);
        var trend = run.Agents[0];
        Assert.Equal("bullish", trend.Stance);
        Assert.StartsWith("Kept its first view because round 2 failed", trend.Error);
    }

    [Fact]
    public async Task LogsThePromptThinkingAndAnswerOfEachAgent()
    {
        var model = new FakeModel(messages => Name(messages) == "Trend"
            ? [new(ChatRole.Assistant, [new TextReasoningContent("Weighing ADX.")]), .. Answer("bullish", 80, "Good.")]
            : [new(ChatRole.Assistant, "nonsense")]);

        var log = (await RunWithLog(model)).Progress.Log.Where(entry => entry.Agent is null or "Trend").ToArray();

        Assert.Contains(log, entry => entry is { Agent: null, Kind: "prompt" } && entry.Text.Contains("12.34 USD"));
        Assert.Contains(log, entry => entry is { Agent: "Trend", Kind: "prompt" } && entry.Text.Contains("Your name is Trend"));
        Assert.Contains(("Trend", "thinking", "Weighing ADX."), log);
        Assert.Contains(log, entry => entry is { Agent: "Trend", Kind: "answer" } && entry.Text.StartsWith("{\"stance\":\"bullish\""));
    }

    [Fact]
    public async Task RuleBasedVotesAreHiddenFromTheAgents()
    {
        var model = new FakeModel(_ => Answer("neutral", 50, "Mixed."));
        await Run(model);

        var system = model.Requests[0][0].Text;
        Assert.DoesNotContain("Rule-based", system);
        Assert.Contains("12.34 USD", system);
        Assert.Contains("1y: 2026-12-24 to 2026-12-24", system);
    }

    [Fact]
    public async Task RunnerJoinsARunInProgressAndSurvivesACrash()
    {
        var team = new CrashingTeam();
        var hub = new Recorder();
        var services = new ServiceCollection().AddSingleton<IAgentTeam>(team).BuildServiceProvider();
        using var runs = new AgentRuns(services.GetRequiredService<IServiceScopeFactory>(), hub, hub, NullLogger<AgentRuns>.Instance);
        var quote = new FakeQuotes().GetLatest(Instrument);

        var first = runs.Start(quote);
        Assert.Same(first, runs.Start(quote));
        await runs.StartAsync(default);
        Assert.Equal("The run stopped unexpectedly.", (await hub.NextFinished()).Error);

        runs.Start(quote);
        Assert.Equal("failed", (await hub.NextFinished()).Status);
        Assert.Equal(2, team.Calls);
        await runs.StopAsync(default);
    }

    private static async Task<(AgentRun Run, List<AgentRun> Steps)> Run(FakeModel model)
    {
        var (run, progress) = await RunWithLog(model);
        return (run, progress.Steps);
    }

    private static async Task<(AgentRun Run, FakeProgress<AgentRun> Progress)> RunWithLog(FakeModel model)
    {
        var progress = new FakeProgress<AgentRun>();
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(20));
        var start = new AgentRun("ABC", "debate", "running", 0, 12.34m, DateTimeOffset.UtcNow, null, null, [], null);
        var run = await new AgentDebate(Fakes.Briefing(), Fakes.Model(model))
            .RunAsync(Instrument, start, progress, timeout.Token);
        return (run, progress);
    }

    private static string Name(IList<ChatMessage> messages) => messages[0].Text.Split("Your name is ")[1].Split('.')[0];

    private static bool IsDebate(IList<ChatMessage> messages) => messages[1].Text.Contains("The other traders' positions");

    private static ChatResponseUpdate[] Answer(string stance, int confidence, string reason) =>
        [new(ChatRole.Assistant, $$"""{"stance":"{{stance}}","confidence":{{confidence}},"reason":"{{reason}}"}""")];

    private sealed class CrashingTeam : IAgentTeam
    {
        public int Calls { get; private set; }
        public Task<AgentRun> RunAsync(QuoteInstrument instrument, AgentRun run, IRunProgress<AgentRun> progress, CancellationToken cancellationToken)
        {
            Calls++;
            throw new InvalidOperationException("bug");
        }
    }

    private sealed class Recorder : ITickerWatchers, IHubContext<QuoteHub, IQuoteUpdates>, IHubClients<IQuoteUpdates>, IQuoteUpdates
    {
        private readonly System.Threading.Channels.Channel<AgentRun> updates = System.Threading.Channels.Channel.CreateUnbounded<AgentRun>();

        public async Task<AgentRun> NextFinished()
        {
            while (true)
            {
                var run = await updates.Reader.ReadAsync().AsTask().WaitAsync(TimeSpan.FromSeconds(10));
                if (run.Status != "running") return run;
            }
        }

        public MarketSnapshot? GetWatched(string connectionId) => null;
        public string[] GetConnections(string ticker) => ["tab"];
        public Task SnapshotUpdated(MarketSnapshot snapshot) => Task.CompletedTask;
        public Task DayTraderUpdated(DayTraderRun run) => Task.CompletedTask;
        public Task AgentLogAdded(AgentLogEntry entry) => Task.CompletedTask;
        public Task AgentRunUpdated(AgentRun run)
        {
            updates.Writer.TryWrite(run);
            return Task.CompletedTask;
        }

        public IHubClients<IQuoteUpdates> Clients => this;
        IQuoteUpdates IHubClients<IQuoteUpdates>.Clients(IReadOnlyList<string> connectionIds) => this;
        IGroupManager IHubContext<QuoteHub, IQuoteUpdates>.Groups => throw new NotSupportedException();
        public IQuoteUpdates All => throw new NotSupportedException();
        public IQuoteUpdates AllExcept(IReadOnlyList<string> excludedConnectionIds) => throw new NotSupportedException();
        public IQuoteUpdates Client(string connectionId) => throw new NotSupportedException();
        public IQuoteUpdates Group(string groupName) => throw new NotSupportedException();
        public IQuoteUpdates GroupExcept(string groupName, IReadOnlyList<string> excludedConnectionIds) => throw new NotSupportedException();
        public IQuoteUpdates Groups(IReadOnlyList<string> groupNames) => throw new NotSupportedException();
        public IQuoteUpdates User(string userId) => throw new NotSupportedException();
        public IQuoteUpdates Users(IReadOnlyList<string> userIds) => throw new NotSupportedException();
    }
}
