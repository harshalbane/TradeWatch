using System.ClientModel;
using Anthropic;
using Microsoft.Extensions.AI;
using OpenAI;

namespace TradeWatch.Service;

/// <summary>Settings for Google Gemini, Claude or any OpenAI-compatible chat API, such as Azure OpenAI or a local Ollama server.</summary>
internal sealed record AiOptions
{
    public string? Endpoint { get; init; }
    /// <summary>The model name, or the deployment name on Azure.</summary>
    public string? Model { get; init; }
    /// <summary>Optional because local servers don't need one.</summary>
    public string? ApiKey { get; init; }
    /// <summary>Optional. A second AI for when this one is out of quota or down.</summary>
    public AiOptions? Backup { get; init; }

    public bool IsConfigured => !string.IsNullOrWhiteSpace(Endpoint) && !string.IsNullOrWhiteSpace(Model)
        && (!(IsGemini || IsClaude) || !string.IsNullOrWhiteSpace(ApiKey));

    public bool IsGemini => BaseUri().Host == "generativelanguage.googleapis.com";

    public bool IsClaude => BaseUri().Host == "api.anthropic.com";

    public Uri BaseUri()
    {
        if (!Uri.TryCreate(Endpoint?.Trim().TrimEnd('/') + "/", UriKind.Absolute, out var uri)
            || uri.Scheme != Uri.UriSchemeHttps && !(uri.Scheme == Uri.UriSchemeHttp && uri.IsLoopback))
        {
            throw new InvalidOperationException("Ai:Endpoint must be an HTTPS URL, or an HTTP URL on this computer.");
        }
        // The Azure portal shows the bare resource address, but the API lives under /openai/v1/.
        return uri.Host.EndsWith(".azure.com", StringComparison.OrdinalIgnoreCase) && uri.AbsolutePath == "/"
            ? new(uri, "openai/v1/")
            : uri;
    }
}

internal static class AiServices
{
    private static readonly TimeSpan RequestTimeout = TimeSpan.FromMinutes(1);

    public static void AddAi(this IServiceCollection services, IConfiguration configuration)
    {
        services.AddTransient<TickerBriefing>();
        services.AddTransient<TickerChat>();
        services.AddTransient<AgentModel>();
        services.AddTransient<IAgentTeam, AgentDebate>();
        services.AddTransient<DayTrader>();
        services.AddTransient<Swarm>();
        services.AddHttpClient<ICrowdSource, StockTwits>(client =>
        {
            client.BaseAddress = new("https://api.stocktwits.com/api/2/");
            client.Timeout = TimeSpan.FromSeconds(10);
            client.DefaultRequestHeaders.UserAgent.ParseAdd("TradeWatch/1.1");
        });
        var options = configuration.GetSection("Ai").Get<AiOptions>() ?? new();
        if (!options.IsConfigured) return;

        services.AddChatClient(provider => options.Backup is { IsConfigured: true } backup
                ? new BackupChatClient(CreateClient(options), CreateClient(backup),
                    provider.GetRequiredService<ILogger<BackupChatClient>>(), TimeProvider.System)
                : CreateClient(options))
            .UseFunctionInvocation(configure: invoker => invoker.MaximumIterationsPerRequest = 4);
    }

    private static IChatClient CreateClient(AiOptions options)
    {
        // Gemini rejects tool results unless its thought signatures are sent back, which the OpenAI client drops.
        if (options.IsGemini)
        {
            return new Google.GenAI.Client(vertexAI: false, apiKey: options.ApiKey,
                httpOptions: new() { Timeout = (int)RequestTimeout.TotalMilliseconds }).AsIChatClient(options.Model)
                // Without thinking, the small Gemini models get simple price comparisons wrong.
                .AsBuilder()
                .ConfigureOptions(chat => chat.Reasoning = new()
                {
                    Effort = chat.Reasoning?.Effort ?? ReasoningEffort.Medium,
                    Output = chat.Reasoning?.Output,
                })
                .Build();
        }
        if (options.IsClaude)
        {
            return new AnthropicClient
            {
                ApiKey = options.ApiKey,
                BaseUrl = options.BaseUri().GetLeftPart(UriPartial.Authority),
                Timeout = RequestTimeout,
            }.AsIChatClient(options.Model)
                // Thinking counts towards the answer's length limit, so more of it could cut the answer short.
                .AsBuilder()
                .ConfigureOptions(chat =>
                {
                    if (chat.Reasoning is { } reasoning) chat.Reasoning = new() { Effort = reasoning.Effort ?? ReasoningEffort.Low, Output = reasoning.Output };
                })
                .Build();
        }
        return new OpenAIClient(
            new ApiKeyCredential(string.IsNullOrWhiteSpace(options.ApiKey) ? "not-needed" : options.ApiKey),
            new OpenAIClientOptions { Endpoint = options.BaseUri(), NetworkTimeout = RequestTimeout })
            .GetChatClient(options.Model).AsIChatClient();
    }
}
