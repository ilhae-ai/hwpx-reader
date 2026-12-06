# 한글(HWPX) 문서 스킬 2종(hwpx-reader, hwpx-writer) 설치 — Windows PowerShell 5.1 이상
#
# Claude Code(%USERPROFILE%\.claude\skills)와 Codex(%USERPROFILE%\.codex\skills)에 스킬 폴더를 복사합니다.
# ChatGPT 웹·앱 채팅, claude.ai 채팅은 스킬이 계정에 저장되므로 이 스크립트로 설치되지 않습니다.
# 그쪽은 zip 파일을 화면에서 직접 올려 주세요(맨 끝 안내 참고).
#
# 실행(PowerShell 창에 붙여 넣기):
#   irm https://hwpx.ilhae.ai/skills/install-skills.ps1 | iex
# 대상 지정:
#   & ([scriptblock]::Create((irm https://hwpx.ilhae.ai/skills/install-skills.ps1))) -Target codex
#   (-Target claude | codex | both)
# 회사 PC에서 실행이 막히면 IT 담당자에게 문의하거나, 웹 화면에서 zip 을 직접 올려 주세요.
# 이미 같은 이름의 스킬이 있으면 지우지 않고 skills-backup\<이름>-날짜시각 으로 옮겨 둔 뒤 설치합니다.

param([ValidateSet('', 'claude', 'codex', 'both')][string]$Target = '')

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'   # 진행 막대가 있으면 PowerShell 5.1 다운로드가 매우 느림
try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch {}

$Base = 'https://hwpx.ilhae.ai/skills'
$Skills = @('hwpx-reader', 'hwpx-writer')
$UserHome = [Environment]::GetFolderPath('UserProfile')
$ClaudeDir = Join-Path $UserHome '.claude'
$CodexDir = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $UserHome '.codex' }

Write-Host ''
Write-Host '== 한글(HWPX) 문서 스킬 설치 =='

# 1. 설치할 곳 정하기
if (-not $Target) {
  $hasClaude = Test-Path $ClaudeDir
  $hasCodex = Test-Path $CodexDir
  if ($hasClaude -and $hasCodex) { $Target = 'both' }
  elseif ($hasClaude) { $Target = 'claude' }
  elseif ($hasCodex) { $Target = 'codex' }
  else {
    # 둘 다 없으면 묻지 않고 끝낸다 (웹·앱 채팅만 쓰는 사람에게 필요 없는 설치를 하지 않게)
    Write-Host '이 컴퓨터에서 Claude Code·Codex 를 찾지 못해 설치하지 않았어요.'
    Write-Host '  이 명령은 Claude Code·Codex 전용이에요. 웹·앱 채팅에서는 아래처럼 zip 을 올려 쓰세요.'
    Write-Host '  Claude Code·Codex 를 쓰려면 먼저 설치하세요(각 회사의 계정·요금제가 필요해요):'
    Write-Host '    Claude Code: https://code.claude.com/docs/ko/quickstart'
    Write-Host '    Codex:       https://developers.openai.com/codex/cli'
    Write-Host '  설치한 뒤 이 명령을 다시 실행하세요.'
    $Target = 'none'
  }
}
$Dests = switch ($Target) {
  'claude' { @(Join-Path $ClaudeDir 'skills') }
  'codex' { @(Join-Path $CodexDir 'skills') }
  'both' { @((Join-Path $ClaudeDir 'skills'), (Join-Path $CodexDir 'skills')) }
  default { @() }
}

# 2. zip 받기 (스크립트 옆에 zip 이 있으면 그걸 쓴다)
$Tmp = Join-Path ([IO.Path]::GetTempPath()) ('hwpx-skills-' + [Guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory -Path $Tmp | Out-Null
$Here = if ($PSCommandPath) { Split-Path -Parent $PSCommandPath } else { '' }

try {
  if ($Dests.Count -gt 0) {
    foreach ($s in $Skills) {
      $zip = Join-Path $Tmp "$s.zip"
      if ($Here -and (Test-Path (Join-Path $Here "$s.zip"))) {
        Copy-Item (Join-Path $Here "$s.zip") $zip
      } else {
        Write-Host "받는 중: $s.zip"
        try { Invoke-WebRequest -Uri "$Base/$s.zip" -OutFile $zip -UseBasicParsing }
        catch { throw "받지 못했어요: $Base/$s.zip (인터넷 연결을 확인해 주세요)" }
      }
      $x = Join-Path $Tmp "x\$s"
      Expand-Archive -Path $zip -DestinationPath $x -Force
      if (-not (Test-Path (Join-Path $x "$s\SKILL.md"))) { throw "zip 안에 $s\SKILL.md 가 없어요. 파일이 손상됐을 수 있어요." }
    }

    # 3. 복사
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    Write-Host ''
    foreach ($d in $Dests) {
      New-Item -ItemType Directory -Path $d -Force | Out-Null
      foreach ($s in $Skills) {
        $to = Join-Path $d $s
        $note = '새로 설치'
        if (Test-Path $to) {
          $bk = Join-Path (Split-Path -Parent $d) 'skills-backup'
          New-Item -ItemType Directory -Path $bk -Force | Out-Null
          Move-Item $to (Join-Path $bk "$s-$stamp")
          $note = "설치 (이전 것은 $bk\$s-$stamp 로 보관)"
        }
        Copy-Item (Join-Path $Tmp "x\$s\$s") $to -Recurse
        Write-Host "  √ $to — $note"
      }
    }
  }

  # 4. Python 확인 — 스킬을 설치했을 때만 (웹·앱 채팅은 Python 이 필요 없음)
  if ($Dests.Count -gt 0) {
  # (hwpx-reader·hwpx-writer 가 씀, 3.7 이상)
  Write-Host ''
  function Find-Python {
    # Microsoft Store 를 여는 가짜 python.exe 는 실행이 실패하므로 걸러진다
    foreach ($c in @(@('py', '-3'), @('python'), @('python3'))) {
      $exe = $c[0]; $rest = @($c | Select-Object -Skip 1)
      if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { continue }
      try {
        # 큰따옴표를 넣지 않는다: Windows PowerShell 5.1 은 외부 프로그램에 넘길 때 큰따옴표를 지워 버린다
        $v = & $exe @rest -c 'import sys; print(sys.version.split()[0]) if sys.version_info >= (3, 7) else sys.exit(1)' 2>$null
        if ($LASTEXITCODE -eq 0 -and $v) { return "$($c -join ' ') ($v)" }
      } catch {}
    }
    return $null
  }
  $py = Find-Python
  if ($py) { Write-Host "Python: $py — hwpx 스킬을 쓸 수 있어요." }
  else {
    Write-Host 'Python 3.7 이상이 없어요. hwpx 스킬은 Python 이 있어야 동작해요.'
    $manual = $true
    if (Get-Command winget -ErrorAction SilentlyContinue) {
      $a = Read-Host 'Python 3.13 을 지금 설치할까요? 내 계정에만 설치하며 관리자 권한은 필요 없어요. (Y/N)'
      if ($a -match '^(y|yes|ㅛ|예|네)$') {
        Write-Host 'Python 설치 중... (1~3분 걸려요)'
        # python.org 설치 프로그램 옵션: 내 계정에만, PATH 에 추가, py 실행기 포함
        & winget install -e --id Python.Python.3.13 --scope user --silent `
          --accept-source-agreements --accept-package-agreements `
          --override '/quiet InstallAllUsers=0 PrependPath=1 Include_launcher=1 InstallLauncherAllUsers=0 Include_test=0'
        # 이 창에도 새 PATH 를 반영해 다시 찾는다
        $env:Path = [Environment]::GetEnvironmentVariable('Path', 'User') + ';' + [Environment]::GetEnvironmentVariable('Path', 'Machine')
        $py = Find-Python
        if ($py) {
          Write-Host "Python 설치 완료: $py" -ForegroundColor Green
          Write-Host '  열려 있는 Claude Code·Codex·터미널은 닫았다가 새로 열어야 Python 을 찾아요.'
          $manual = $false
        } else {
          Write-Host 'Python 설치를 확인하지 못했어요. PowerShell 창을 닫고 새로 열어 이 명령을 다시 실행해 보세요.' -ForegroundColor Yellow
          Write-Host '  그래도 안 되면 회사 PC 보안 정책으로 막혔을 수 있어요.'
        }
      } else { Write-Host 'Python 은 설치하지 않았어요.' }
    }
    if ($manual) {
      Write-Host '  직접 설치: https://www.python.org/downloads/ 에서 받아 설치할 때'
      Write-Host '  첫 화면 아래 "Add python.exe to PATH" 를 꼭 체크하세요. 설치 뒤 Claude Code·Codex 를 새로 여세요.'
    }
  }
  }

  # 5. 안내
  Write-Host ''
  if ($Dests.Count -gt 0) {
    Write-Host '끝났어요. Claude Code·Codex 를 새로 열면 스킬 목록에 hwpx-reader, hwpx-writer 가 보여요.'
  }
  Write-Host 'ChatGPT 웹·앱 채팅, claude.ai 채팅에서 쓰려면 zip 을 직접 올려야 해요(압축 풀지 않기):'
  Write-Host '  ChatGPT: 플러그인 › 스킬 › 추가 › 컴퓨터에서 업로드'
  Write-Host '  claude.ai: 설정 › 기능 › 스킬 › 업로드'
  Write-Host '  zip 받기: https://hwpx.ilhae.ai/ (첫 화면 ''웹·앱 채팅에 올리기'')'
}
catch {
  Write-Host ''
  Write-Host "설치하지 못했어요: $($_.Exception.Message)" -ForegroundColor Red
}
finally {
  Remove-Item $Tmp -Recurse -Force -ErrorAction SilentlyContinue
}
