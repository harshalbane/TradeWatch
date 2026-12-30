using System.Runtime.CompilerServices;
using System.Text.Json;
using System.Text.RegularExpressions;
using Microsoft.Extensions.AI;
using Microsoft.Extensions.Logging.Abstractions;

namespace TradeWatch.Service.Tests;

public partial class SwarmTests
{
    private static readonly QuoteInstrument Instrument = new("ABC", "XNYS");

    [Fact]
    public async Task InvestorsReadEachOtherAndTheResultShowsWhoConvincedWhom()
    {
        // Investor 0 posts first. Investor 1 is in another group, and is won over by that post in round 2.
        var model = new FakeModel(messages => Reply(messages, (round, id) => (round, id) switch
        {
            (1, 0) => new { investor = id, action = "post", text = "Cheap at 12 times earnings.", stance = "bullish" },
            (2, 1) => new { investor = id, action = "reply", replyTo = 0, text = "That makes sense.", likes = new[] { 0 }, stance = "bullish", swayedBy = 0 },
            (_, 0) => new { investor = id, action = "none", stance = "bullish" },
            (3, 1) => new { investor = id, action = "none", stance = "bullish" },
            _ => new { investor = id, action = "none", stance = "neutral" },
        }));

        var (run, progress) = await Run(model);

        Assert.Equal(("done", null, 20), (run.Status, run.Error, run.Investors.Length));
        Assert.Equal([(1, 1, 19), (2, 2, 18), (3, 2, 18)], run.Rounds.Select(round => (round.Number, round.Bullish, round.Neutral)));
        Assert.Equal(("neutral", "bullish"), (run.Investors[1].FirstStance, run.Investors[1].Stance));
        Assert.Equal(1, run.Posts[0].Likes);
        Assert.Equal([1], run.Posts[0].Convinced);
        Assert.Equal(0, run.Posts[1].ReplyTo);
        // One casting call, then four groups in each of three rounds.
        Assert.Equal(13, model.Requests.Count);
        Assert.Contains(model.Requests, messages => Prompt(messages).StartsWith("Round 2") && Prompt(messages).Contains("#0 Person0 (Kind0): Cheap at 12 times earnings."));
        Assert.Equal(13, progress.Log.Count(line => line.Kind == "answer" && line.Text.EndsWith("fake-model)")));
        Assert.Equal([0, 1, 2, 3], progress.Steps.Select(step => step.Rounds.Length));
    }

    [Fact]
    public async Task AFailedGroupIsReportedAndItsInvestorsReactLater()
    {
        var model = new FakeModel(messages => Prompt(messages).StartsWith("Round 1") && Ids(messages).Contains(3)
            ? throw new HttpRequestException("secret") : Reply(messages, Neutral));

        var (run, _) = await Run(model);

        Assert.Equal("done", run.Status);
        Assert.Equal("1 of 4 groups didn't answer, so their investors sat this round out. The AI provider isn't reachable.", run.Rounds[0].Problem);
        Assert.Equal((15, 20), (run.Rounds[0].Neutral, run.Rounds[1].Neutral));
        Assert.Null(run.Rounds[1].Problem);
    }

    [Theory]
    [InlineData("Make up 20 people")]
    [InlineData("Round 1")]
    public async Task FailsOpenlyWhenMostOfTheCrowdIsMissing(string failingPrompt)
    {
        var model = new FakeModel(messages => Prompt(messages).Contains(failingPrompt) ? throw new HttpRequestException("secret") : Reply(messages, Neutral));

        var (run, _) = await Run(model);

        Assert.Equal(("failed", "The AI provider isn't reachable."), (run.Status, run.Error));
        Assert.Empty(run.Rounds);
    }

    [Fact]
    public async Task StoppingARunStopsTheAiCalls()
    {
        using var client = new StuckAfterCasting();
        using var stop = new CancellationTokenSource();
        var running = Start(client, new FakeProgress<SwarmRun>(), stop.Token);
        // All four groups must be waiting at once, which also proves they run at the same time.
        await client.AllGroupsWaiting.Task.WaitAsync(TimeSpan.FromSeconds(10));

        await stop.CancelAsync();

        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => running.WaitAsync(TimeSpan.FromSeconds(10)));
        await client.AllGroupsStopped.Task.WaitAsync(TimeSpan.FromSeconds(10));
        Assert.Equal(1 + Swarm.Groups, client.Calls);
    }

    [Fact]
    public void MovesThatBreakTheRulesAreIgnored()
    {
        var discussion = new SwarmDiscussion(Enumerable.Range(0, 4).Select(id =>
            new SwarmInvestor(id, $"Person{id}", "Kind", "Background", "Evidence", "none", "often", null, null)), new Random(1));
        int[] everyone = [0, 1, 2, 3];
        Assert.Equal(0, discussion.Apply(1, everyone, [Post(0, "First"), new(1, "none", null, null, null, "neutral", null)]));

        var rejected = discussion.Apply(2, [0, 1, 2],
        [
            new(0, "reply", 0, "Answering myself", [0], "bearish", 0),
            new(1, "reply", 99, "Answering nobody", [0, 0, 99], "bullish", 99),
            Post(1, "A second move"),
            new(2, "post", null, "No clear view", null, "very bullish", null),
            Post(3, "I wasn't active"),
        ]);

        Assert.Equal(5, rejected);
        var post = Assert.Single(discussion.Posts);
        Assert.Equal(1, post.Likes);
        Assert.Empty(post.Convinced);
        Assert.Equal(["bullish", "neutral", null, null], discussion.Investors.Select(investor => investor.Stance));
    }

    private static SwarmMove Post(int investor, string text) => new(investor, "post", null, text, null, "bullish", null);

    private static object Neutral(int round, int id) => new { investor = id, action = "none", stance = "neutral" };

    private static async Task<(SwarmRun Run, FakeProgress<SwarmRun> Progress)> Run(IChatClient client)
    {
        var progress = new FakeProgress<SwarmRun>();
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(20));
        return (await Start(client, progress, timeout.Token), progress);
    }

    private static Task<SwarmRun> Start(IChatClient client, FakeProgress<SwarmRun> progress, CancellationToken cancellationToken)
    {
        var start = new SwarmRun("ABC", "running", 12.34m, DateTimeOffset.UtcNow, null, Swarm.Rounds, [], [], [], null);
        return new Swarm(Fakes.Briefing(), new FakeCrowd([]), Fakes.Model(client), NullLogger<Swarm>.Instance, new AlwaysActive())
            .RunAsync(Instrument, start, progress, cancellationToken);
    }

    private static string Prompt(IEnumerable<ChatMessage> messages) => messages.Last().Text;

    private static int[] Ids(IEnumerable<ChatMessage> messages) =>
        [.. InvestorLine().Matches(Prompt(messages)).Select(match => int.Parse(match.Groups[1].Value))];

    private static ChatResponseUpdate[] Reply(IList<ChatMessage> messages, Func<int, int, object> move) => Prompt(messages) is var prompt && prompt.StartsWith("Round ")
        ? Json(new { moves = Ids(messages).Select(id => move(prompt[6] - '0', id)) })
        : Cast();

    private static ChatResponseUpdate[] Cast() => Json(new
    {
        people = Enumerable.Range(0, 20).Select(id => new
        {
            name = $"Person{id}", kind = $"Kind{id}", background = "Patient.", openTo = "Good earnings", position = "owns", activity = "often",
        }),
    });

    private static ChatResponseUpdate[] Json(object value) => [new(ChatRole.Assistant, JsonSerializer.Serialize(value))];

    [GeneratedRegex(@"^(\d+)\. Person", RegexOptions.Multiline)]
    private static partial Regex InvestorLine();

    private sealed class AlwaysActive : Random
    {
        public override double NextDouble() => 0;
    }

    /// <summary>Makes up the cast, then never answers a group until it is cancelled.</summary>
    private sealed class StuckAfterCasting : IChatClient
    {
        private int calls;
        private int stopped;
        public int Calls => calls;
        public TaskCompletionSource AllGroupsWaiting { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);
        public TaskCompletionSource AllGroupsStopped { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);

        public async Task<ChatResponse> GetResponseAsync(IEnumerable<ChatMessage> messages, ChatOptions? options = null, CancellationToken cancellationToken = default)
        {
            var call = Interlocked.Increment(ref calls);
            if (call == 1) return Cast().ToChatResponse();
            if (call == 1 + Swarm.Groups) AllGroupsWaiting.TrySetResult();
            try
            {
                await Task.Delay(Timeout.Infinite, cancellationToken);
            }
            finally
            {
                if (Interlocked.Increment(ref stopped) == Swarm.Groups) AllGroupsStopped.TrySetResult();
            }
            throw new InvalidOperationException();
        }

        public async IAsyncEnumerable<ChatResponseUpdate> GetStreamingResponseAsync(IEnumerable<ChatMessage> messages, ChatOptions? options = null,
            [EnumeratorCancellation] CancellationToken cancellationToken = default)
        {
            await Task.CompletedTask;
            yield break;
        }

        public object? GetService(Type serviceType, object? serviceKey = null) => null;
        public void Dispose() { }
    }
}
