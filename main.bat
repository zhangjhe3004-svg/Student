@echo off
cd /d "%~dp0"
echo Project: https://github.com/zhangjhe3004-svg/Student
echo Based on: https://github.com/yatori-dev/yatori-go-console
set "PY=python"
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
"%PY%" -X utf8 "scripts\Í³Ò»Æô¶¯.py"
"%PY%" -X utf8 "scripts\repair_dirty.py" --config "config.yaml"
echo Project: https://github.com/zhangjhe3004-svg/Student
@pause
