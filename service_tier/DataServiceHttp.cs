using System.Text.Json;

namespace TradeWatch.Service;

/// <summary>A failure the data service explained in words that are safe to show users.</summary>
internal sealed class DataServiceException(string message) : Exception(message);

/// <summary>Calls the Python data service's internal endpoints and turns failures into readable reasons.</summary>
internal static class DataServiceHttp
{
    /// <summary>The named HTTP client for calls that may wait on Yahoo.</summary>
    public const string ClientName = "Intraday";

    private static readonly JsonSerializerOptions JsonOptions = new(JsonSerializerDefaults.Web)
    {
        RespectRequiredConstructorParameters = true,
        RespectNullableAnnotations = true,
    };

    public static async Task<T> SendAsync<T>(this HttpClient client, HttpMethod method, string path,
        CancellationToken cancellationToken, object? body = null)
    {
        using var request = new HttpRequestMessage(method, path);
        if (body is not null) request.Content = JsonContent.Create(body, options: JsonOptions);
        using var response = await client.SendAsync(request, cancellationToken);
        if (response.IsSuccessStatusCode)
        {
            return await response.Content.ReadFromJsonAsync<T>(JsonOptions, cancellationToken)
                ?? throw new JsonException("The data service returned a null response.");
        }
        string? detail = null;
        if (response.Content.Headers.ContentType?.MediaType == "application/json")
        {
            var error = await response.Content.ReadFromJsonAsync<JsonElement>(cancellationToken);
            if (error.ValueKind == JsonValueKind.Object && error.TryGetProperty("detail", out var value)
                && value.ValueKind == JsonValueKind.String)
            {
                detail = value.GetString();
            }
        }
        throw new DataServiceException(detail ?? $"The data service failed ({(int)response.StatusCode}).");
    }

    /// <summary>Runs a call and returns the reason instead of throwing when it fails in an expected way.</summary>
    public static async Task<(T? Result, string? Error)> TryAsync<T>(Func<Task<T>> load, string subject, ILogger logger,
        CancellationToken stoppingToken) where T : class
    {
        try
        {
            return (await load(), null);
        }
        catch (Exception ex) when (ex is DataServiceException or HttpRequestException or JsonException
            || ex is OperationCanceledException && !stoppingToken.IsCancellationRequested)
        {
            logger.LogWarning("Could not refresh {Subject}: {Reason}", subject, ex.Message);
            return (null, ex switch
            {
                DataServiceException => ex.Message,
                OperationCanceledException => "Yahoo took too long to respond.",
                JsonException => "The data service returned an unexpected response.",
                _ => "The Python data service isn't reachable.",
            });
        }
    }
}
