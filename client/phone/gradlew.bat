@echo off
setlocal
set "JAVA_EXE=java.exe"
if defined JAVA_HOME set "JAVA_EXE=%JAVA_HOME%\bin\java.exe"
pushd "%~dp0"
"%JAVA_EXE%" -classpath "gradle\wrapper\gradle-wrapper.jar" org.gradle.wrapper.GradleWrapperMain %*
set "RESULT=%ERRORLEVEL%"
popd
exit /b %RESULT%
