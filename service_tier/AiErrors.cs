using System.ClientModel;
using Anthropic.Exceptions;
using Google.GenAI;

namespace TradeWatch.Service;

/// <summary>Turns AI provider failures into messages that are safe and useful to show.</summary>
internal static class AiErrors
{
    public static bool IsExpected(Exception ex) => ex is ClientResultException or ApiException or AnthropicException or HttpRequestException
        or OperationCanceledException or IOException or AggregateException;

    /// <summary>Whether waiting a little and trying again could help.</summary>
    public static bool IsTemporary(Exception ex) => Status(ex) is 429 or 500 or 502 or 503 or 504 or 529;

    public static int? Status(Exception ex) => ex switch
    {
        ClientResultException { Status: > 0 } failed => failed.Status,
        // Google reports a bad key as a 400.
        ApiException failed when failed.Message.Contains("API key", StringComparison.OrdinalIgnoreCase) => 401,
        ApiException failed => (int)failed.StatusCode,
        // Claude reports an empty balance as a 400.
        AnthropicApiException failed when failed.Message.Contains("credit balance", StringComparison.OrdinalIgnoreCase) => 402,
        AnthropicApiException failed => (int)failed.StatusCode,
        _ => null,
    };

    public static string Explain(Exception ex) => Status(ex) switch
    {
        401 or 403 => "The AI provider rejected the API key. Check Ai:ApiKey.",
        402 => "The AI account is out of credits. Add credits with the provider, or set up a backup AI.",
        404 => "The AI model wasn't found. Check Ai:Endpoint and Ai:Model.",
        429 => "The AI provider's rate limit or quota was reached. Wait a minute and try again.",
        503 or 529 => "The AI model is overloaded right now. Try again in a moment.",
        { } status => $"The AI provider returned an error ({status}).",
        null when ex is OperationCanceledException => "The AI took too long to answer.",
        null => "The AI provider isn't reachable.",
    };
}
