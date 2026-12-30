using TradeWatch.Service;

var builder = WebApplication.CreateBuilder(args);
// Without this, a website could point its own domain at this computer and use the service from your browser.
builder.Configuration["AllowedHosts"] ??= "localhost;127.0.0.1";
var configuredAddress = builder.Configuration["DataService:BaseUrl"] ?? "http://127.0.0.1:8000";
if (!Uri.TryCreate(configuredAddress.TrimEnd('/') + "/", UriKind.Absolute, out var baseAddress)
    || baseAddress.Scheme is not ("http" or "https")
    || baseAddress.Query.Length != 0
    || baseAddress.Fragment.Length != 0)
{
    throw new InvalidOperationException("DataService:BaseUrl must be an absolute HTTP(S) base URL.");
}

builder.Services.AddHttpClient<DataServiceClient>(client =>
{
    client.BaseAddress = baseAddress;
    client.Timeout = TimeSpan.FromSeconds(5);
});
builder.Services.AddHttpClient(DataServiceHttp.ClientName, client =>
{
    client.BaseAddress = baseAddress;
    client.Timeout = TimeSpan.FromSeconds(12);
});
builder.Services.AddHybridCache();
builder.Services.AddTransient<IMarketData, CachedMarketData>();
builder.Services.AddSingleton<IAgentSource, LocalAgents>();
builder.Services.AddSingleton<TickerResearch>();
builder.Services.AddSingleton<QuotePoller>();
builder.Services.AddHostedService(services => services.GetRequiredService<QuotePoller>());
builder.Services.AddSingleton<ILiveQuotes>(services => services.GetRequiredService<QuotePoller>());
builder.Services.AddSingleton<ITickerWatchers>(services => services.GetRequiredService<QuotePoller>());
builder.Services.AddAi(builder.Configuration);
builder.Services.AddSingleton<AgentRuns>();
builder.Services.AddHostedService(services => services.GetRequiredService<AgentRuns>());
builder.Services.AddSingleton<DayTraderRuns>();
builder.Services.AddHostedService(services => services.GetRequiredService<DayTraderRuns>());
builder.Services.AddSingleton<SwarmRuns>();
builder.Services.AddHostedService(services => services.GetRequiredService<SwarmRuns>());
builder.Services.AddSignalR()
    .AddHubOptions<ChatHub>(options => options.MaximumReceiveMessageSize = 256 * 1024);
builder.Services.AddOpenApi();

var app = builder.Build();
if (app.Environment.IsDevelopment())
{
    app.MapOpenApi();
}
// Browsers don't apply CORS to WebSockets, so stop other websites from spending AI credits.
var webSockets = new WebSocketOptions();
foreach (var origin in builder.Configuration.GetSection("AllowedOrigins").Get<string[]>()
    ?? ["http://localhost:5173", "http://127.0.0.1:5173"])
{
    webSockets.AllowedOrigins.Add(origin);
}
app.UseWebSockets(webSockets);
app.MapGet("/health", () => TypedResults.Ok(new { status = "ok" }));
app.MapMarketData();
app.MapQuotes();
app.MapHub<QuoteHub>("/hubs/quotes");
app.MapHub<ChatHub>("/hubs/chat");

app.Run();
