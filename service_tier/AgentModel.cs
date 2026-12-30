using System.Diagnostics;
using System.Text.Json;
using Microsoft.Agents.AI;
using Microsoft.Extensions.AI;

namespace TradeWatch.Service;

/// <summary>Asks the AI for a structured answer, with retries and a debug log. Shared by every AI agent.</summary>
internal sealed class AgentModel(ILogger<AgentModel> logger, IChatClient? client = null)
{
    private const int MaxRetries = 3;

    private sealed record Reply<T>(IList<ChatMessage> Messages, string Text, UsageDetails? Usage, string? Model, T? Answer) where T : class;

    public const string NotConfigured = "AI isn't set up yet. Add the Ai settings (see the readme), then restart.";
    public const string InvalidFormat = "Its answer didn't follow the required format.";

    public bool IsConfigured => client is not null;
    public string Name => client?.GetService<ChatClientMetadata>()?.DefaultModelId ?? "unknown model";

    /// <summary>Creates a Microsoft Agent Framework agent that uses the configured AI. Check IsConfigured first.</summary>
    public ChatClientAgent CreateAgent(string name, string instructions) => new(client!, new ChatClientAgentOptions
    {
        Name = name,
        ChatOptions = Options(8000, instructions),
        UseProvidedChatClientAsIs = true,
    });

    /// <summary>Returns the answer and its raw text, or the reason there isn't one. Callers must still check the values.</summary>
    public Task<(T? Answer, string? Text, string? Error)> AskAsync<T>(string agent, IReadOnlyList<ChatMessage> messages,
        IRunLog log, CancellationToken cancellationToken) where T : class =>
        TryAsync(agent, async () =>
        {
            var response = await client!.GetResponseAsync<T>(messages, Options(4000), cancellationToken: cancellationToken);
            return new Reply<T>(response.Messages, response.Text, response.Usage, response.ModelId, response.TryGetResult(out var answer) ? answer : null);
        }, log, cancellationToken);

    /// <summary>Asks an agent made by CreateAgent. Returns the same as the other overload.</summary>
    public Task<(T? Answer, string? Text, string? Error)> AskAsync<T>(ChatClientAgent agent, string prompt, IRunLog log,
        CancellationToken cancellationToken) where T : class =>
        TryAsync(agent.Name!, async () =>
        {
            var response = await agent.RunAsync<T>(prompt, cancellationToken: cancellationToken);
            T? answer = null;
            try
            {
                answer = response.Result;
            }
            catch (Exception ex) when (ex is JsonException or InvalidOperationException)
            {
                // The caller gets the invalid format error.
            }
            // The framework wraps the provider's response twice when it asks for a structured answer.
            var original = (response.RawRepresentation as AgentResponse)?.RawRepresentation as ChatResponse;
            return new Reply<T>(response.Messages, response.Text, response.Usage, original?.ModelId, answer);
        }, log, cancellationToken);

    private static ChatOptions Options(int maxOutputTokens, string? instructions = null) => new()
    {
        Instructions = instructions,
        MaxOutputTokens = maxOutputTokens,
        Reasoning = new() { Output = ReasoningOutput.Summary },
    };

    private async Task<(T? Answer, string? Text, string? Error)> TryAsync<T>(string agent, Func<Task<Reply<T>>> ask,
        IRunLog log, CancellationToken cancellationToken) where T : class
    {
        for (var attempt = 0; ; attempt++)
        {
            var watch = Stopwatch.StartNew();
            try
            {
                var reply = await ask();
                var thinking = string.Concat(reply.Messages.SelectMany(message => message.Contents)
                    .OfType<TextReasoningContent>().Select(content => content.Text)).Trim();
                if (thinking.Length > 0) await log.LogAsync(agent, "thinking", thinking);
                await log.LogAsync(agent, "answer",
                    $"{reply.Text.Trim()}\n({watch.Elapsed.TotalSeconds:0.0}s, {reply.Usage?.InputTokenCount} tokens in, {reply.Usage?.OutputTokenCount} out{(reply.Model is null ? "" : $", {reply.Model}")})");
                return (reply.Answer, reply.Text, reply.Answer is null ? InvalidFormat : null);
            }
            catch (Exception ex) when (attempt < MaxRetries && AiErrors.IsTemporary(ex))
            {
                var wait = (AiErrors.Status(ex) == 429 ? 15 : 4) * (attempt + 1);
                await log.LogAsync(agent, "info", $"{AiErrors.Explain(ex).Split(". ")[0]}. Retry {attempt + 1} of {MaxRetries} in {wait}s");
                await Task.Delay(TimeSpan.FromSeconds(wait), cancellationToken);
            }
            catch (Exception ex) when (!cancellationToken.IsCancellationRequested && AiErrors.IsExpected(ex))
            {
                logger.LogWarning("The {Agent} agent failed: {Reason}", agent, ex.Message);
                return (null, null, AiErrors.Explain(ex));
            }
        }
    }
}
