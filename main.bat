@echo off
cd /d "%~dp0"
echo Project: https://github.com/zhangjhe3004-svg/Student
echo Based on: https://github.com/yatori-dev/yatori-go-console
echo Tip: phone + SMS code login -^> 手机验证码登录刷课.bat
set "PY=python"
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
"%PY%" -X utf8 "scripts\统一启动.py"
"%PY%" -X utf8 "scripts\repair_dirty.py" --config "config.yaml"
echo Project: https://github.com/zhangjhe3004-svg/Student
@pause
