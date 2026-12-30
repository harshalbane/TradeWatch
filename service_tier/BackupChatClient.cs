using System.Runtime.CompilerServices;
using Microsoft.Extensions.AI;

namespace TradeWatch.Service;

/// <summary>
/// Sends requests to the main AI, and to the backup for a few minutes when the main one is out of quota or down.
/// A rejected key or a wrong model name doesn't switch, so a setup mistake stays visible.
/// </summary>
internal sealed class BackupChatClient(IChatClient main, IChatClient backup, ILogger<BackupChatClient> logger, TimeProvider time)
    : DelegatingChatClient(main)
{
    private static readonly TimeSpan BackupPeriod = TimeSpan.FromMinutes(5);
    private long backupUntil;

    private bool UsesBackup => time.GetUtcNow().UtcTicks < Volatile.Read(ref backupUntil);

    public override async Task<ChatResponse> GetResponseAsync(IEnumerable<ChatMessage> messages, ChatOptions? options = null,
        CancellationToken cancellationToken = default)
    {
        var request = messages.ToList();
        if (!UsesBackup)
        {
            try
            {
                return await base.GetResponseAsync(request, options, cancellationToken);
            }
            catch (Exception ex) when (ShouldSwitch(ex, cancellationToken))
            {
                Switch(ex);
            }
        }
        return await backup.GetResponseAsync(WithoutThinking(request), options, cancellationToken);
    }

    public override async IAsyncEnumerable<ChatResponseUpdate> GetStreamingResponseAsync(IEnumerable<ChatMessage> messages,
        ChatOptions? options = null, [EnumeratorCancellation] CancellationToken cancellationToken = default)
    {
        var request = messages.ToList();
        if (!UsesBackup)
        {
            await using var updates = base.GetStreamingResponseAsync(request, options, cancellationToken).GetAsyncEnumerator(cancellationToken);
            var started = false;
            while (true)
            {
                try
                {
                    if (!await updates.MoveNextAsync()) yield break;
                }
                // Once part of an answer is on screen, starting again with another AI would garble it.
                catch (Exception ex) when (!started && ShouldSwitch(ex, cancellationToken))
                {
                    Switch(ex);
                    break;
                }
                started = true;
                yield return updates.Current;
            }
        }
        await foreach (var update in backup.GetStreamingResponseAsync(WithoutThinking(request), options, cancellationToken))
        {
            yield return update;
        }
    }

    private static bool ShouldSwitch(Exception ex, CancellationToken cancellationToken) => !cancellationToken.IsCancellationRequested
        && AiErrors.IsExpected(ex) && AiErrors.Status(ex) is null or 402 or 429 or >= 500;

    private void Switch(Exception ex)
    {
        Volatile.Write(ref backupUntil, (time.GetUtcNow() + BackupPeriod).UtcTicks);
        logger.LogWarning("Using the backup AI for {Minutes} minutes. {Reason}", BackupPeriod.TotalMinutes, AiErrors.Explain(ex));
    }

    // Thinking is signed by the provider that wrote it, and another provider rejects it.
    private static IEnumerable<ChatMessage> WithoutThinking(IEnumerable<ChatMessage> messages) => messages.Select(message =>
    {
        if (!message.Contents.Any(content => content is TextReasoningContent)) return message;
        var copy = message.Clone();
        copy.Contents = [.. message.Contents.Where(content => content is not TextReasoningContent)];
        return copy;
    });

    protected override void Dispose(bool disposing)
    {
        if (disposing) backup.Dispose();
        base.Dispose(disposing);
    }
}
