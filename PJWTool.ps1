<#
===============================================================================
 PJWTool  -  "Please Just Work"
===============================================================================
 One place for every command that is KNOWN TO WORK for this project, so the
 working procedure never has to be rediscovered.

 Usage:   .\tools\PJWTool.ps1 <command>

 Commands
   status         Tool versions, board connection, boot mode, flash contents,
                  repo vs build-copy sync state.  START HERE.
   sync           Copy source-of-record (repo) -> model-zoo build copy.
   build          Headless STM32CubeIDE build of the build copy.
   flash          Full FOUR-REGION flash (app, weights, ecblob, FSBL). Use this
                  instead of trusting the model-zoo deploy (see NOTES).
   flash-emotion  Flash the emotion network weights to 0x70400000.
   deploy         Model-zoo deploy (regenerates detector, builds, PARTIAL flash).
   stock          Flash ST's known-good prebuilt image (board/HW bisect helper).
   verify         Read back flash regions and compare against local files.
   regs           Dump core registers (dev mode only; finds a hung PC).
   all            sync + build + flash
   help           This text.

-------------------------------------------------------------------------------
 NOTES - hard-won facts. Do not re-derive these.
-------------------------------------------------------------------------------
 BOOT MODE (one switch selects it on the DK):
   dev mode         = switch RIGHT  -> flashing / debugging
   boot from flash  = switch LEFT   -> running the firmware
   Always power-cycle (unplug/replug USB) after changing it. After a firmware
   hang a reset alone may not free the debug port.

 In BOOT-FROM-FLASH the SWD debug port is CLOSED: "Error: Unable to get core ID"
 is EXPECTED there and does not mean the board is broken. You cannot read the PC
 of running firmware.

 In DEV mode the core idles in the boot ROM, so PC = 0x1800xxxx is NORMAL and
 tells you nothing.

 FLASH MAP (external XSPI2 NOR):
   0x70000000  FSBL            (FSBL/ai_fsbl.hex, signed, ~62 kB)
   0x70100000  signed app      (<proj>_signed.bin)
   0x70380000  detector weights(network_atonbuf.xSPI2.bin)
   0x70400000  emotion weights (emotion_data.hex / .xSPI2.bin, 412 kB)
   0x71380000  ecblob          (ModelZoo/ecblob.bin, epoch-controller blobs)

 MODEL-ZOO DEPLOY IS PARTIALLY BROKEN (common/stm32ai_local/build.py):
   * --extload is only appended, and the FSBL / ecblob / weights flash steps only
     run, when serial_number is truthy (lines ~506 and ~527).
   * With no stlink_serial_number set, the deploy writes ONLY the signed app and
     still prints "deployment complete".
   * You cannot fix it via YAML: config validation coerces the serial number
     004300403234510E37333934 into "inf" (E37 parses as scientific notation).
   => Therefore: use `deploy` to BUILD/generate, then ALWAYS `flash` afterwards.

 UART IS NOT A CONSOLE HERE: the app printf()s to USART1 (PE5/PE6) but nothing
 appears on the ST-LINK VCP. Do not treat UART silence as evidence.

 DEV-MODE GDB currently cannot load the app: "Cannot access memory at address
 0x34000fa4" (AXISRAM1_S @0x34000400). Needs extra N6 debug setup.

 POWER: LD5 green = 5V rail OK. JP2 selects the 5V source (inputs are NOT OR-ed):
 STLK = CN6/ST-LINK (default), USB1 = CN18 (up to 3A), 5V_VIN = CN8 (0.8A).
===============================================================================
#>

param([Parameter(Position=0)][string]$Command = 'help')

$ErrorActionPreference = 'Continue'
$ProgressPreference    = 'SilentlyContinue'

# --- make sure machine+user PATH is visible (CubeProgrammer lives there) ------
$env:Path = [Environment]::GetEnvironmentVariable('Path','Machine') + ';' +
            [Environment]::GetEnvironmentVariable('Path','User')    + ';' +
            'C:\Users\alexi\.local\bin'

# --- paths -------------------------------------------------------------------
$REPO      = Split-Path $PSScriptRoot -Parent
$VEND      = Join-Path $REPO 'firmware\STM32N6-FaceDetection'
$MZ_ROOT   = 'C:\Users\alexi\Desktop\stm32ai-modelzoo-services'
$BUILDCOPY = Join-Path $MZ_ROOT 'application_code\face_detection\STM32N6'
$PROJ      = Join-Path $BUILDCOPY 'Application\STM32N6570-DK\STM32CubeIDE'
$OUT       = Join-Path $PROJ 'ModelZoo'
$PROJNAME  = 'STM32N6570-DK_GettingStarted_FaceDetection'
$WS        = 'C:\m\ws_pjw'
$VENV_PY   = Join-Path $MZ_ROOT '.venv\Scripts\python.exe'
$DEPLOY_CFG= 'deployment_fd_n6_blazeface.yaml'

# newest installed CubeIDE wins (so installing 1.17+/1.19 is picked up for free)
$IDE = Get-ChildItem 'C:\ST' -Directory -ErrorAction SilentlyContinue |
       Where-Object Name -like 'STM32CubeIDE*' | Sort-Object Name -Descending |
       ForEach-Object { Join-Path $_.FullName 'STM32CubeIDE\stm32cubeide.exe' } |
       Where-Object { Test-Path $_ } | Select-Object -First 1

$PROG = 'STM32_Programmer_CLI'
$EL   = 'C:\Program Files\STMicroelectronics\STM32Cube\STM32CubeProgrammer\bin\ExternalLoader\MX66UW1G45G_STM32N6570-DK.stldr'

# CubeIDE's INSTALL FOLDER NAME IS NOT THE VERSION. Updating CubeIDE through its
# own updater keeps the original folder name (e.g. STM32CubeIDE_1.16.0) while the
# product is much newer. Always resolve plugin tools by NEWEST directory, never
# by a hardcoded path.
$IDE_BASE  = if ($IDE) { Split-Path $IDE -Parent } else { $null }
function Newest-Plugin ([string]$pattern, [string]$relExe) {
    if (-not $IDE_BASE) { return $null }
    $p = Get-ChildItem (Join-Path $IDE_BASE 'plugins') -Directory -ErrorAction SilentlyContinue |
         Where-Object Name -like $pattern | Sort-Object Name -Descending |
         ForEach-Object { Join-Path $_.FullName $relExe } |
         Where-Object { Test-Path $_ } | Select-Object -First 1
    return $p
}
$GDBSERVER = Newest-Plugin '*stlink-gdb-server*' 'tools\bin\ST-LINK_gdbserver.exe'
$GDB       = Newest-Plugin '*gnu-tools-for-stm32*' 'tools\bin\arm-none-eabi-gdb.exe'
$OBJCOPY   = Newest-Plugin '*gnu-tools-for-stm32*' 'tools\bin\arm-none-eabi-objcopy.exe'
$CP_BIN    = 'C:\Program Files\STMicroelectronics\STM32Cube\STM32CubeProgrammer\bin'

# --- flash map ---------------------------------------------------------------
$MAP = @(
  @{ name='signed app';       file={ Join-Path $OUT "${PROJNAME}_signed.bin" };                 addr='0x70100000' }
  @{ name='detector weights'; file={ Join-Path $BUILDCOPY 'Model\STM32N6570-DK\network_atonbuf.xSPI2.bin' }; addr='0x70380000' }
  @{ name='ecblob';           file={ Join-Path $OUT 'ecblob.bin' };                             addr='0x71380000' }
  @{ name='FSBL';             file={ Join-Path $BUILDCOPY 'FSBL\ai_fsbl.hex' };                 addr=$null }  # address inside hex
)

function Say ($m){ Write-Host $m }
function Ok  ($m){ Write-Host "  [ OK ] $m" -ForegroundColor Green }
function Bad ($m){ Write-Host "  [FAIL] $m" -ForegroundColor Red }
function Note($m){ Write-Host "  [info] $m" -ForegroundColor DarkGray }
function Head($m){ Write-Host ""; Write-Host "=== $m ===" -ForegroundColor Cyan }

function Test-DevMode {
    $out = & $PROG -c port=SWD mode=HOTPLUG 2>&1
    $id  = $out | Select-String -Pattern 'Device ID\s*:\s*(0x\w+)'
    if ($id) { return @{ ok=$true;  msg=($id.Matches[0].Groups[1].Value) } }
    return @{ ok=$false; msg='no core (board is in BOOT-FROM-FLASH, or unpowered)' }
}

function Require-DevMode {
    $d = Test-DevMode
    if (-not $d.ok) {
        Bad "cannot reach the core: $($d.msg)"
        Say ""
        Say "  FIX: set the boot switch to the RIGHT (dev mode), then UNPLUG and"
        Say "       REPLUG the USB cable, then re-run."
        return $false
    }
    Ok "core reachable (Device ID $($d.msg)) - dev mode"
    return $true
}

# NOTE: do NOT name the parameter $Args - it collides with PowerShell's automatic
# $Args variable and the splat expands wrongly ("Wrong verify command use" errors).
function Invoke-Prog ([string[]]$ProgArgs, [string]$What) {
    $out = & $PROG -c port=SWD mode=HOTPLUG -el "$EL" -hardRst @ProgArgs -v 2>&1
    $good = $out | Select-String -Pattern 'Download verified successfully'
    $err  = $out | Select-String -Pattern 'Error'
    if ($good) { Ok "$What" ; return $true }
    Bad "$What"
    $err | Select-Object -First 3 | ForEach-Object { Note $_.Line.Trim() }
    return $false
}

# =============================================================================
switch ($Command.ToLower()) {

'status' {
    Head 'tools'
    if ($IDE) {
        Ok "CubeIDE exe: $IDE"
        $ep = Join-Path $IDE_BASE '.eclipseproduct'
        if (Test-Path $ep) {
            $v = (Get-Content $ep | Select-String 'version=').Line
            Note "Eclipse platform $($v -replace 'version=','')  <-- folder name is NOT the version"
        }
        function PluginName($exe){ if($exe){ Split-Path (Split-Path (Split-Path (Split-Path $exe -Parent) -Parent) -Parent) -Leaf } else { '?' } }
        Note "toolchain : $(PluginName $GDB)"
        Note "gdbserver : $(PluginName $GDBSERVER)"
    } else { Bad 'no STM32CubeIDE found under C:\ST' }
    $pv = (& $PROG --version 2>&1 | Select-String 'STM32CubeProgrammer v').Line
    if ($pv) { Ok ("CubeProgrammer: " + $pv.Trim()) } else { Bad 'STM32_Programmer_CLI not on PATH' }
    if (Test-Path $VENV_PY) { Ok 'model-zoo venv present' } else { Bad "venv missing: $VENV_PY" }
    if (Test-Path $EL) { Ok 'external loader present' } else { Bad "external loader missing: $EL" }

    Head 'board'
    $d = Test-DevMode
    if ($d.ok) { Ok "core reachable (Device ID $($d.msg)) => DEV MODE" }
    else { Note "core NOT reachable => board is in BOOT-FROM-FLASH (normal when running), or unpowered" }
    $ll = & $PROG -l 2>&1 | Select-String 'Board Name|ST-LINK SN'
    $ll | Select-Object -First 2 | ForEach-Object { Note $_.Line.Trim() }

    Head 'source of record vs build copy'
    foreach ($f in @('Application\STM32N6570-DK\Src\main.c',
                     'Application\STM32N6570-DK\STM32CubeIDE\.project',
                     'Application\STM32N6570-DK\STM32CubeIDE\.cproject')) {
        $a = Join-Path $VEND $f ; $b = Join-Path $BUILDCOPY $f
        if (-not (Test-Path $b)) { Bad "$f missing in build copy"; continue }
        $ha = (Get-FileHash $a).Hash ; $hb = (Get-FileHash $b).Hash
        if ($ha -eq $hb) { Ok "$f in sync" } else { Bad "$f DIFFERS -> run: PJWTool sync" }
    }
    $msm = Join-Path $BUILDCOPY 'MiniSlotMachine\Src\minislotmachine.c'
    if (Test-Path $msm) { Ok 'MiniSlotMachine present in build copy' } else { Bad 'MiniSlotMachine missing -> run: PJWTool sync' }

    Head 'build artifacts'
    foreach ($m in $MAP) {
        $p = & $m.file
        if (Test-Path $p) { Ok ("{0,-17} {1,8:N0} KB  {2}" -f $m.name, ((Get-Item $p).Length/1KB), (Split-Path $p -Leaf)) }
        else { Bad "$($m.name) MISSING -> run: PJWTool build   ($p)" }
    }
    $em = Join-Path $VEND 'Model\STM32N6570-DK\emotion_data.hex'
    if (Test-Path $em) { Ok 'emotion weights hex present' } else { Bad "emotion weights hex missing: $em" }
}

'sync' {
    Head 'sync source-of-record -> build copy'
    foreach ($f in @('Application\STM32N6570-DK\Src\main.c',
                     'Application\STM32N6570-DK\Inc\gt911_conf.h',
                     'Application\STM32N6570-DK\STM32CubeIDE\.project',
                     'Application\STM32N6570-DK\STM32CubeIDE\.cproject')) {
        $a = Join-Path $VEND $f
        if (Test-Path $a) { Copy-Item $a (Join-Path $BUILDCOPY $f) -Force; Ok $f }
        else { Note "skip (absent): $f" }
    }
    robocopy (Join-Path $VEND 'MiniSlotMachine') (Join-Path $BUILDCOPY 'MiniSlotMachine') /E /NFL /NDL /NJH /NJS /NP | Out-Null
    Ok 'MiniSlotMachine/'
    robocopy (Join-Path $VEND 'STM32Cube_FW_N6\Drivers\BSP\Components\gt911') (Join-Path $BUILDCOPY 'STM32Cube_FW_N6\Drivers\BSP\Components\gt911') /E /NFL /NDL /NJH /NJS /NP | Out-Null
    Ok 'gt911 BSP component'
    foreach ($f in @('emotion.c','emotion.h','stai_emotion.c','stai_emotion.h','emotion_ecblobs.h','emotion_data.xSPI2.bin','emotion_data.hex')) {
        $a = Join-Path $VEND "Model\STM32N6570-DK\$f"
        if (Test-Path $a) { Copy-Item $a (Join-Path $BUILDCOPY "Model\STM32N6570-DK\$f") -Force }
    }
    Ok 'emotion network files'
    Note 'NOTE: deletions are not propagated; remove stale files in the build copy by hand.'
}

'build' {
    Head 'headless CubeIDE build'
    if (-not $IDE) { Bad 'no CubeIDE found'; break }
    Note "using $IDE"
    New-Item -ItemType Directory -Force $WS | Out-Null
    & $IDE --launcher.suppressErrors -nosplash `
        -application org.eclipse.cdt.managedbuilder.core.headlessbuild `
        -data $WS -import $PROJ -cleanBuild "$PROJNAME/ModelZoo" 2>&1 |
      Select-String -Pattern 'Build Finished|error:|undefined reference' |
      ForEach-Object { Note $_.Line.Trim() }
    $elf = Join-Path $OUT "$PROJNAME.elf"
    if (Test-Path $elf) { Ok "ELF built ($([math]::Round((Get-Item $elf).Length/1KB,1)) KB)" } else { Bad 'no ELF produced' }
}

'flash' {
    Head 'FULL four-region flash'
    if (-not (Require-DevMode)) { break }
    $allok = $true
    foreach ($m in $MAP) {
        $p = & $m.file
        if (-not (Test-Path $p)) { Bad "$($m.name): file missing ($p)"; $allok=$false; continue }
        $pa = if ($m.addr) { @('-w', $p, $m.addr) } else { @('-w', $p) }
        if (-not (Invoke-Prog $pa "$($m.name) -> $(if($m.addr){$m.addr}else{'(address in hex)'})")) { $allok=$false }
    }
    if ($allok) {
        Say ""
        Ok 'all regions verified'
        Say "  NEXT: boot switch LEFT, power-cycle, and the app should run."
    } else {
        Say ""
        Bad 'at least one region failed - do NOT expect the board to boot'
    }
}

'flash-emotion' {
    Head 'flash emotion weights @0x70400000'
    if (-not (Require-DevMode)) { break }
    $hex = Join-Path $VEND 'Model\STM32N6570-DK\emotion_data.hex'
    if (-not (Test-Path $hex)) { Bad "missing $hex"; break }
    Invoke-Prog @('-w', $hex) 'emotion weights (address baked in hex = 0x70400000)' | Out-Null
}

'deploy' {
    Head 'model-zoo deploy (build/generate only - flashing is PARTIAL!)'
    if (-not (Test-Path $VENV_PY)) { Bad "venv missing: $VENV_PY"; break }
    Push-Location (Join-Path $MZ_ROOT 'face_detection')
    & $VENV_PY stm32ai_main.py --config-path ./config_file_examples/ --config-name $DEPLOY_CFG 2>&1 |
        Select-String -Pattern 'results ->|deployment complete|Error|error executing' |
        ForEach-Object { Note $_.Line.Trim() }
    Pop-Location
    Say ""
    Note 'REMINDER: the deploy only writes the signed app. Now run:  PJWTool flash'
}

'stock' {
    Head "flash ST's known-good prebuilt image (hardware bisect)"
    if (-not (Require-DevMode)) { break }
    $hex = Join-Path $VEND 'Binary\STM32N6570-DK\STM32N6570-DK_GettingStarted_FaceDetection.hex'
    if (-not (Test-Path $hex)) { Bad "missing $hex"; break }
    Note 'self-contained (FSBL + app + detector weights); does NOT touch 0x70400000'
    if (Invoke-Prog @('-w', $hex) "ST prebuilt image") {
        Say "  NEXT: switch LEFT + power-cycle. If face detection appears, the BOARD is fine"
        Say "        and any failure of our build is a software/toolchain problem."
    }
}

'verify' {
    Head 'read back flash and compare with local files'
    if (-not (Require-DevMode)) { break }
    $checks = @(
      @{ n='emotion weights @0x70400000'; a='0x70400000'; f=(Join-Path $VEND 'Model\STM32N6570-DK\emotion_data.xSPI2.bin') }
      @{ n='detector weights @0x70380000'; a='0x70380000'; f=(Join-Path $BUILDCOPY 'Model\STM32N6570-DK\network_atonbuf.xSPI2.bin') }
    )
    foreach ($c in $checks) {
        if (-not (Test-Path $c.f)) { Note "skip $($c.n): no local file"; continue }
        # NOTE: -r32 fails with 0x10 ("failed to read the requested memory content"); 0x20 works.
        $out = & $PROG -c port=SWD mode=HOTPLUG -el "$EL" -r32 $c.a 0x20 2>&1
        $line = ($out | Select-String -Pattern "^$($c.a)\s*:" | Select-Object -First 1).Line
        if (-not $line) {
            Bad "$($c.n): could not read back"
            Note 'Read-back is flaky and board-state dependent ("failed to read the requested'
            Note 'memory content") even when the flash content is fine. Try a power-cycle into'
            Note 'dev mode. The authoritative check is the "Download verified successfully"'
            Note 'reported by PJWTool flash at write time.'
            continue
        }
        $words = ($line -split ':')[1].Trim() -split '\s+'
        $b = [System.IO.File]::ReadAllBytes($c.f)
        $exp = 0..3 | ForEach-Object { $i=$_*4; '{0:X2}{1:X2}{2:X2}{3:X2}' -f $b[$i+3],$b[$i+2],$b[$i+1],$b[$i] }
        $got = $words | ForEach-Object { $_ -replace '^0x','' }
        if (($exp -join ' ') -eq ($got -join ' ')) { Ok "$($c.n) matches local file" }
        else { Bad "$($c.n) MISMATCH"; Note "flash: $($got -join ' ')"; Note "file : $($exp -join ' ')" }
    }
}

'regs' {
    Head 'core registers (dev mode only)'
    if (-not (Require-DevMode)) { break }
    & $PROG -c port=SWD mode=HOTPLUG -coreReg 2>&1 |
        Select-String -Pattern 'PC|LR|SP|XPSR' | ForEach-Object { Note $_.Line.Trim() }
    Say ""
    Note 'PC 0x1800xxxx = boot ROM idling (NORMAL in dev mode, means nothing).'
    Note 'PC 0x34xxxxxx = the application is executing from AXISRAM.'
}

'gdb' {
    Head 'dev-mode RAM load under GDB (diagnose a hang)'
    if (-not (Require-DevMode)) { break }
    if (-not $GDBSERVER) { Bad 'no ST-LINK_gdbserver found'; break }
    if (-not $GDB)       { Bad 'no arm-none-eabi-gdb found'; break }
    $elf = Join-Path $OUT "$PROJNAME.elf"
    if (-not (Test-Path $elf)) { Bad "no ELF - run: PJWTool build"; break }
    Note "gdbserver: $GDBSERVER"

    Get-Process 'ST-LINK_gdbserver' -ErrorAction SilentlyContinue | Stop-Process -Force -Confirm:$false
    Start-Sleep -Milliseconds 500
    $log = 'C:\m\pjw_gdbserver.log'
    $p = Start-Process -FilePath $GDBSERVER `
         -ArgumentList '-p','61234','-l','1','-d','-s','-cp',$CP_BIN,'-m','1','-g' `
         -RedirectStandardOutput $log -WindowStyle Hidden -PassThru
    Start-Sleep -Seconds 4
    if ($p.HasExited) {
        Bad 'gdbserver exited immediately'
        Get-Content $log -ErrorAction SilentlyContinue | Select-Object -Last 6 | ForEach-Object { Note $_ }
        break
    }
    Ok 'gdbserver listening on :61234'

    & $GDB -batch -ex 'set confirm off' -ex 'set pagination off' `
        -ex 'target extended-remote :61234' -ex 'monitor reset' -ex 'load' `
        -ex 'break assert_failed' -ex 'break CameraPipeline_Init' -ex 'break LCD_init' `
        -ex 'continue' -ex 'echo === STOP 1 ===`n' -ex 'bt' `
        -ex 'continue' -ex 'echo === STOP 2 ===`n' -ex 'bt' `
        -ex 'continue' -ex 'echo === STOP 3 ===`n' -ex 'bt' `
        $elf 2>&1 | Select-Object -Last 40 | ForEach-Object { Note $_ }

    Get-Process 'ST-LINK_gdbserver' -ErrorAction SilentlyContinue | Stop-Process -Force -Confirm:$false
    Say ''
    Note 'A breakpoint that is REACHED means init got that far; the first one that is'
    Note 'never reached brackets the hang. "Cannot access memory at 0x34000xxx" means'
    Note 'AXISRAM is not accessible to the debugger (N6 dev-mode debug setup issue).'
}

'all' {
    & $PSCommandPath 'sync'
    & $PSCommandPath 'build'
    & $PSCommandPath 'flash'
}

default {
    Get-Content $PSCommandPath | Select-Object -First 62 |
        Where-Object { $_ -notmatch '^<#|^#>' } | ForEach-Object { Write-Host $_ }
}
}
