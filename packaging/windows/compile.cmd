@echo off
rem SPDX-FileCopyrightText: 2026 Digital Archon
rem SPDX-License-Identifier: GPL-3.0-or-later
setlocal
cd /d "%~dp0"
"%SystemRoot%\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /target:winexe /platform:x64 /optimize+ /win32icon:dateacher.ico /resource:payload.zip,Payload /reference:System.IO.Compression.dll /reference:Microsoft.CSharp.dll /out:Setup.exe Setup.cs
exit /b %errorlevel%
