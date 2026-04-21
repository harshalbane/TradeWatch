@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0"

if "%TRADINGVIEW_MCP_COMMAND%"=="" set "TRADINGVIEW_MCP_COMMAND=uvx"
if "%TRADINGVIEW_MCP_ARGS%"=="" set "TRADINGVIEW_MCP_ARGS=tradingview-mcp-server"
if "%MIROFISH_ANALYSIS_MAX_WAIT_SEC%"=="" set "MIROFISH_ANALYSIS_MAX_WAIT_SEC=35"
if "%MIROFISH_SETUP_INLINE_WAIT_SEC%"=="" set "MIROFISH_SETUP_INLINE_WAIT_SEC=8"
if "%MIROFISH_REQUEST_TIMEOUT_SEC%"=="" set "MIROFISH_REQUEST_TIMEOUT_SEC=300"
if "%MIROFISH_MAX_SETUP_WAIT_SEC%"=="" set "MIROFISH_MAX_SETUP_WAIT_SEC=600"

set "MIROFISH_ROOT=%~dp0MiroFish-Offline"
set "MIROFISH_BACKEND=%MIROFISH_ROOT%\backend"

set "OLLAMA_EXE="
for /f "delims=" %%P in ('where ollama 2^>nul') do (
	if not defined OLLAMA_EXE set "OLLAMA_EXE=%%P"
)

set "OLLAMA_HEALTH=0"
for /f %%H in ('powershell -NoProfile -Command "try { $r = Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:11434/api/tags' -TimeoutSec 3; if ($r.StatusCode -eq 200) { '1' } else { '0' } } catch { '0' }"') do set "OLLAMA_HEALTH=%%H"

if "%OLLAMA_HEALTH%"=="0" (
	echo [TradeWatch] Ollama is not running. Starting Ollama...
	if defined OLLAMA_EXE (
		taskkill /IM ollama.exe /F >nul 2>nul
		powershell -NoProfile -Command "Start-Process -FilePath '%OLLAMA_EXE%' -ArgumentList 'serve' -WindowStyle Minimized" >nul 2>nul
		timeout /t 10 /nobreak >nul
		set "OLLAMA_HEALTH=0"
		for /f %%H in ('powershell -NoProfile -Command "try { $r = Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:11434/api/tags' -TimeoutSec 3; if ($r.StatusCode -eq 200) { '1' } else { '0' } } catch { '0' }"') do set "OLLAMA_HEALTH=%%H"
		if "%OLLAMA_HEALTH%"=="1" (
			echo [TradeWatch] Ollama is live on http://127.0.0.1:11434
		) else (
			echo [TradeWatch] Ollama still unavailable after restart. MiroFish will fall back.
		)
	) else (
		echo [TradeWatch] Ollama CLI not found in PATH. Start Ollama Desktop manually.
	)
) else (
	echo [TradeWatch] Ollama already running.
)

if /I "%TRADINGVIEW_MCP_COMMAND%"=="uvx" (
	where uvx >nul 2>nul
	if errorlevel 1 (
		echo [TradeWatch] TradingView MCP note: uvx was not found in PATH.
		echo [TradeWatch] Install uv or set TRADINGVIEW_MCP_COMMAND to a working executable.
	) else (
		echo [TradeWatch] TradingView MCP ready via: %TRADINGVIEW_MCP_COMMAND% %TRADINGVIEW_MCP_ARGS%
	)
)

if exist "%MIROFISH_BACKEND%\run.py" (
	if not exist "%MIROFISH_ROOT%\.env" (
		if exist "%MIROFISH_ROOT%\.env.example" (
			copy /Y "%MIROFISH_ROOT%\.env.example" "%MIROFISH_ROOT%\.env" >nul
			echo [TradeWatch] Created MiroFish-Offline\.env from .env.example
		)
	)

	set "MIRO_HEALTH=0"
	for /f %%H in ('powershell -NoProfile -Command "try { $r = Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:5001/health' -TimeoutSec 3; if ($r.StatusCode -eq 200) { '1' } else { '0' } } catch { '0' }"') do set "MIRO_HEALTH=%%H"

	if "%MIRO_HEALTH%"=="1" (
		echo [TradeWatch] MiroFish backend already running.
	) else (
		set "NEO4J_UP=0"
		for /f %%N in ('powershell -NoProfile -Command "try { $r = Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:7474/' -TimeoutSec 3; if ($r.StatusCode -lt 400) { '1' } else { '0' } } catch { '0' }"') do set "NEO4J_UP=%%N"

		if "!NEO4J_UP!"=="0" (
			echo [TradeWatch] WARNING: Neo4j not detected on port 7474.
			echo [TradeWatch] MiroFish needs Neo4j to work. Start it:
			echo [TradeWatch]   docker run -d --name neo4j -p 7474:7474 -p 7687:7687 -e NEO4J_AUTH=neo4j/mirofish neo4j:5.15-community
			echo [TradeWatch] Skipping MiroFish start -- local-agent fallback will be used.
		) else (
			set "MIRO_PY=python"
			if exist "%MIROFISH_BACKEND%\.venv311\Scripts\python.exe" set "MIRO_PY=.venv311\Scripts\python.exe"
			if exist "%MIROFISH_BACKEND%\.venv\Scripts\python.exe" if "!MIRO_PY!"=="python" set "MIRO_PY=.venv\Scripts\python.exe"

			echo [TradeWatch] Starting local MiroFish backend in a new terminal...
			echo [TradeWatch] MiroFish backend python: !MIRO_PY!
			start "MiroFish Backend" cmd /k "cd /d "%MIROFISH_BACKEND%" && !MIRO_PY! run.py"

			set "MIRO_HEALTH=0"
			for /f %%H in ('powershell -NoProfile -Command "$ok='0'; for($i=0; $i -lt 12; $i++){ try { $r = Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:5001/health' -TimeoutSec 3; if($r.StatusCode -eq 200){ $ok='1'; break } } catch {}; Start-Sleep -Seconds 2 }; $ok"') do set "MIRO_HEALTH=%%H"

			if "!MIRO_HEALTH!"=="1" (
				echo [TradeWatch] MiroFish backend is live on http://127.0.0.1:5001
			) else (
				echo [TradeWatch] MiroFish backend still unavailable. Using local fallback.
			)
		)
	)
) else (
	echo [TradeWatch] MiroFish backend not found at MiroFish-Offline\backend\run.py
	echo [TradeWatch] Continuing with local fallback agents.
)

if exist ".venv\Scripts\python.exe" (
	".venv\Scripts\python.exe" main.py
) else (
	python main.py
)

set "TW_EXIT=%ERRORLEVEL%"
if not "%TW_EXIT%"=="0" (
	echo [TradeWatch] App exited with error code %TW_EXIT%.
	echo [TradeWatch] Press any key to close this window.
	pause >nul
)
exit /b %TW_EXIT%
