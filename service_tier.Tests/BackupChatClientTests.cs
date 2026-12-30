using System.Net;
using Anthropic.Exceptions;
using Microsoft.Extensions.AI;
using Microsoft.Extensions.Logging.Abstractions;

namespace TradeWatch.Service.Tests;

public class BackupChatClientTests
{
    private static readonly ChatMessage[] Question = [new(ChatRole.User, "Hi")];
    private readonly Clock clock = new();
    private readonly FakeModel backup = new(_ => [new(ChatRole.Assistant, "backup")]);

    [Theory]
    [InlineData(402)]
    [InlineData(429)]
    [InlineData(503)]
    [InlineData(529)]
    public async Task UsesTheBackupForAWhileThenTriesTheMainAiAgain(int status)
    {
        var failing = true;
        var main = new FakeModel(_ => failing ? throw Failure(status) : [new(ChatRole.Assistant, "main")]);
        using var client = Create(main);

        Assert.Equal("backup", (await client.GetResponseAsync(Question)).Text);
        failing = false;
        Assert.Equal("backup", (await client.GetResponseAsync(Question)).Text);
        Assert.Single(main.Requests);

        clock.Now += TimeSpan.FromMinutes(6);
        Assert.Equal("main", (await client.GetResponseAsync(Question)).Text);
    }

    [Theory]
    [InlineData(400)]
    [InlineData(401)]
    [InlineData(404)]
    public async Task ASetupMistakeIsNotHiddenByTheBackup(int status)
    {
        using var client = Create(new FakeModel(_ => throw Failure(status)));

        await Assert.ThrowsAnyAsync<AnthropicApiException>(() => client.GetResponseAsync(Question));
        Assert.Empty(backup.Requests);
    }

    [Fact]
    public async Task AStreamSwitchesOnlyBeforeTheAnswerStarts()
    {
        using var early = Create(new FakeModel(_ => throw Failure(429)));
        Assert.Equal("backup", (await early.GetStreamingResponseAsync(Question).ToChatResponseAsync()).Text);

        using var late = Create(new FakeModel(_ => [new(ChatRole.Assistant, "Half an ans")], Failure(503)));
        var seen = "";
        await Assert.ThrowsAnyAsync<AnthropicApiException>(async () =>
        {
            await foreach (var update in late.GetStreamingResponseAsync(Question)) seen += update.Text;
        });
        Assert.Equal("Half an ans", seen);
    }

    [Fact]
    public async Task TheBackupDoesNotGetTheMainAisSignedThinking()
    {
        using var client = Create(new FakeModel(_ => throw Failure(429)));
        ChatMessage earlier = new(ChatRole.Assistant, [new TextReasoningContent("Hmm") { ProtectedData = "signature" }, new TextContent("Hello")]);

        await client.GetResponseAsync([.. Question, earlier]);

        Assert.IsType<TextContent>(Assert.Single(backup.Requests.Single()[1].Contents));
        Assert.Equal(2, earlier.Contents.Count);
    }

    private BackupChatClient Create(IChatClient main) => new(main, backup, NullLogger<BackupChatClient>.Instance, clock);

    private static AnthropicApiException Failure(int status) =>
        new AnthropicUnexpectedStatusCodeException { StatusCode = (HttpStatusCode)status, ResponseBody = "" };

    private sealed class Clock : TimeProvider
    {
        public DateTimeOffset Now { get; set; } = new(2026, 12, 30, 12, 0, 0, TimeSpan.Zero);
        public override DateTimeOffset GetUtcNow() => Now;
    }
}
