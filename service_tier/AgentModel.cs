using System.Diagnostics;
using Microsoft.Extensions.AI;

namespace TradeWatch.Service;

/// <summary>Asks the AI for a structured answer, with retries and a debug log. Shared by every AI agent.</summary>
internal sealed class AgentModel(ILogger<AgentModel> logger, IChatClient? client = null)
{
    private const int MaxRetries = 3;

    public const string NotConfigured = "AI isn't set up yet. Add the Ai settings (see the readme), then restart.";
    public const string InvalidFormat = "Its answer didn't follow the required format.";

    public bool IsConfigured => client is not null;
    public string Name => client?.GetService<ChatClientMetadata>()?.DefaultModelId ?? "unknown model";

    /// <summary>Returns the answer and its raw text, or the reason there isn't one. Callers must still check the values.</summary>
    public async Task<(T? Answer, string? Text, string? Error)> AskAsync<T>(string agent, IReadOnlyList<ChatMessage> messages,
        IRunLog log, CancellationToken cancellationToken) where T : class
    {
        for (var attempt = 0; ; attempt++)
        {
            var watch = Stopwatch.StartNew();
            try
            {
                var response = await client!.GetResponseAsync<T>(messages, new ChatOptions
                {
                    MaxOutputTokens = 4000,
                    Reasoning = new() { Output = ReasoningOutput.Summary },
                }, cancellationToken: cancellationToken);
                var thinking = string.Concat(response.Messages.SelectMany(message => message.Contents)
                    .OfType<TextReasoningContent>().Select(content => content.Text)).Trim();
                if (thinking.Length > 0) await log.LogAsync(agent, "thinking", thinking);
                await log.LogAsync(agent, "answer",
                    $"{response.Text.Trim()}\n({watch.Elapsed.TotalSeconds:0.0}s, {response.Usage?.InputTokenCount} tokens in, {response.Usage?.OutputTokenCount} out)");
                return response.TryGetResult(out var answer) ? (answer, response.Text, null) : (null, response.Text, InvalidFormat);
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
