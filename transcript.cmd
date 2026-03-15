@echo off
setlocal

if "%~1"=="" goto :help
if /I "%~1"=="help" goto :help
if /I "%~1"=="--help" goto :help
if /I "%~1"=="-h" goto :help
if /I "%~1"=="/?" goto :help

set "SCRIPT_DIR=%~dp0"
set "SCRIPT_PATH=%SCRIPT_DIR%youtube_bilingual_transcript.py"
set "URL=%~1"
shift

where py >nul 2>nul
if %ERRORLEVEL%==0 (
    py -3 "%SCRIPT_PATH%" --url "%URL%" --left-language es %*
    exit /b %ERRORLEVEL%
)

where python >nul 2>nul
if %ERRORLEVEL%==0 (
    python "%SCRIPT_PATH%" --url "%URL%" --left-language es %*
    exit /b %ERRORLEVEL%
)

echo Python was not found on PATH.
echo Install Python and retry.
exit /b 1

:help
echo.
echo transcript
echo.
echo Create a bilingual YouTube transcript with Spanish on the left and English on the right.
echo The output defaults to a text file on your Desktop.
echo.
echo Usage:
echo   transcript ^<url^> [extra args]
echo.
echo Default behavior:
echo   - Passes --left-language es to the main Python script
echo   - Leaves --out unset, so the Python script writes to Desktop automatically
echo   - Uses caption tracks first, then speech-to-text fallback if needed
echo.
echo Common forms:
echo   transcript "https://www.youtube.com/watch?v=QBvu74vJGuo"
echo   transcript "https://www.youtube.com/watch?v=QBvu74vJGuo" --out "C:\temp\thubten.txt"
echo   transcript "https://www.youtube.com/watch?v=QBvu74vJGuo" --timestamps on
echo   transcript "https://www.youtube.com/watch?v=QBvu74vJGuo" --column-width 72
echo   transcript "https://www.youtube.com/watch?v=QBvu74vJGuo" --model base
echo.
echo Extra args you can pass through:
echo   --out PATH           Write to a specific output file
echo   --timestamps MODE    auto, on, or off
echo   --column-width N     Width of each transcript column
echo   --model NAME         Whisper fallback model: tiny, base, small, etc.
echo   --left-language LANG Override the default left column language
echo.
echo Examples:
echo   transcript "https://youtu.be/QBvu74vJGuo"
echo   transcript "https://youtu.be/QBvu74vJGuo" --out "C:\temp\transcript.txt"
echo   transcript "https://youtu.be/QBvu74vJGuo" --timestamps off --column-width 80
echo   transcript "https://youtu.be/QBvu74vJGuo" --left-language source
echo.
echo Notes:
echo   - The first argument must be the YouTube URL.
echo   - Anything after the URL is forwarded to youtube_bilingual_transcript.py.
echo   - This wrapper expects the Python script to live beside transcript.cmd.
echo.
exit /b 0
