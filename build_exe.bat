@echo off
setlocal
cd /d "%~dp0"
echo === VirtualDJ - Rekordbox konverter: exe keszites ===
echo.

if not exist vdj2rekordbox.py goto nincsfajl
if not exist vdj2rekordbox.ico goto nincsikon

set PY=
py -3 --version >nul 2>&1
if not errorlevel 1 set PY=py -3
if defined PY goto vanpython
python --version >nul 2>&1
if not errorlevel 1 set PY=python
if not defined PY goto nincspython

:vanpython
echo Python: 
%PY% --version
echo.
echo PyInstaller telepitese / frissitese (internet kell)...
%PY% -m pip install --upgrade pip pyinstaller
if errorlevel 1 goto hiba

echo.
echo Regi build torlese...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
del /q *.spec >nul 2>&1

echo Exe epitese ikonnal: %~dp0vdj2rekordbox.ico
%PY% -m PyInstaller --onefile --windowed --clean --icon "%~dp0vdj2rekordbox.ico" --add-data "%~dp0vdj2rekordbox.ico;." --name VDJ-Rekordbox-konverter vdj2rekordbox.py
if errorlevel 1 goto hiba
if not exist "dist\VDJ-Rekordbox-konverter.exe" goto hiba

ie4uinit.exe -show >nul 2>&1

echo.
echo KESZ: %~dp0dist\VDJ-Rekordbox-konverter.exe
echo (Uj fajlnev, hogy a Windows ne a regi ikont mutassa.)
pause
exit /b 0

:nincsfajl
echo HIBA: a vdj2rekordbox.py nincs ebben a mappaban: %~dp0
goto hiba

:nincsikon
echo HIBA: a vdj2rekordbox.ico nincs ebben a mappaban: %~dp0
echo Tedd ide a vdj2rekordbox.ico fajlt (a build_exe.bat melle), es inditsd ujra.
goto hiba

:nincspython
echo HIBA: a Python nem talalhato. Telepitsd a python.org-rol,
echo es az telepitoben pipald be az "Add python.exe to PATH" opciot.
echo Utana inditsd ujra ezt a fajlt.
goto hiba

:hiba
echo.
echo Az epites nem sikerult. Masold ki a fenti hibauzenetet es kuldd el.
pause
exit /b 1
