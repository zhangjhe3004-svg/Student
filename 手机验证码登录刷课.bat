@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Project: https://github.com/zhangjhe3004-svg/Student
echo Based on: https://github.com/yatori-dev/yatori-go-console
echo.
echo ============================================================
echo  学习通：手机号 + 短信验证码登录
echo ============================================================
echo  1. 按课程链接刷课
echo  2. 登录后用数字选择课程
echo ============================================================
echo.

set "PY=C:/Users/zhang/AppData/Local/Programs/Python/Python312/python.exe"
if not exist "%PY%" set "PY=python"

set "PHONE="
set "COURSE="
set "MODE="

set /p "PHONE=请输入手机号（11 位）："
set /p "MODE=请选择模式（1=课程链接，2=数字选课，默认 1）："

if "%MODE%"=="2" goto :SELECT_BY_NUMBER

set /p "COURSE=请粘贴课程链接（或直接输入课程名）："
"%PY%" -X utf8 "scripts\手机号验证码登录刷课.py" --phone "%PHONE%" --course-link "%COURSE%"
goto :AFTER_RUN

:SELECT_BY_NUMBER
"%PY%" -X utf8 "scripts\手机号验证码登录刷课.py" --phone "%PHONE%" --select-course

:AFTER_RUN
if errorlevel 1 goto :done

echo.
echo 刷课结束，检查并自动修复“满进度未通过”的视频……
"%PY%" -X utf8 "scripts\repair_dirty.py" --config "config.yaml"

:done
echo.
echo Project: https://github.com/zhangjhe3004-svg/Student
@pause
