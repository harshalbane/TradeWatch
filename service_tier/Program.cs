using TradeWatch.Service;

var builder = WebApplication.CreateBuilder(args);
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
builder.Services.AddHybridCache();
builder.Services.AddTransient<IMarketData, CachedMarketData>();
builder.Services.AddOpenApi();

var app = builder.Build();
if (app.Environment.IsDevelopment())
{
    app.MapOpenApi();
}
app.MapGet("/health", () => TypedResults.Ok(new { status = "ok" }));
app.MapMarketData();

app.Run();
