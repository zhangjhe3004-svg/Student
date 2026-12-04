@echo off
cd /d "%~dp0"
echo Project: https://github.com/zhangjhe3004-svg/Student
echo Based on: https://github.com/yatori-dev/yatori-go-console
set "PY=python"
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
"%PY%" -X utf8 "scripts\修复版学时提交.py" --config "config.yaml"
echo Project: https://github.com/zhangjhe3004-svg/Student
@pause
