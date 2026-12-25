# freefield 설치 (Windows · NVIDIA 그래픽카드)
#
#   install_freefield.bat 을 더블클릭하거나:
#   powershell -ExecutionPolicy Bypass -File install_freefield.ps1 [-CheckOnly] [-Move] [-Yes] [-Undo]
#
#   -CheckOnly  이 PC 에서 되는지와 받을 것만 보여 주고 끝냄 (아무것도 설치하지 않음)
#   -Move       '멈춘 사진에 카메라 움직임' 모델도 함께 받기
#   -Yes        묻지 않고 설치
#   -Undo       이 파일이 남긴 고정 설정 지우기 (freefield 자체는 바탕화면 창에서 uninstall)
#
# 하는 일: 그래픽카드·드라이버·디스크를 확인하고, freefield 공식 실행 파일(start.ps1)을 검토한 버전 그대로 받아
# 파일이 바뀌지 않았는지 확인한 뒤 실행한다. 모델은 배경음악·효과음·사진 선명하게·누끼에 필요한 것만 받는다.
# MiniMax H3 묶음(video-h3)은 받지 않는다. 모델 사용 허가가 한국을 제외한다.
# Windows PowerShell 5.1 과 7 에서 돈다.

param([switch]$CheckOnly, [switch]$Move, [switch]$Yes, [switch]$Undo)

$ErrorActionPreference = 'Stop'
try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch {}

# 검토한 버전 (2026-12-21). 올릴 때는 소스를 다시 읽고 세 값을 함께 바꾼다.
$Ref = '5d5545fa9cf3d77eaf7403250b759245873f2b04'
$LauncherSha = '2832aa6cce0d098b18ded5ab5fa5f6953b4b8eacce4ba4a64e947c954e2b3282'
$Image = 'ghcr.io/neuregex/freefield@sha256:2d063cfa4a94ec0b7d0b2ed34e4ddf912044c2fc56096e2eb70e283fd4bf59cd'
$ImageGb = 20          # 프로그램이 차지하는 공간 (여유 포함)

function Say([string]$Kind, [string]$Text) {
  switch ($Kind) {
    'ok'    { Write-Host "  [확인] $Text" -ForegroundColor Green }
    'warn'  { Write-Host "  [주의] $Text" -ForegroundColor Yellow }
    'bad'   { Write-Host "  [안 됨] $Text" -ForegroundColor Red }
    'step'  { Write-Host ''; Write-Host $Text -ForegroundColor Cyan }
    default { Write-Host "         $Text" }
  }
}

function Ask([string]$Question, [bool]$Default) {
  if ($Yes) { return $Default }
  if ($Default) { $mark = ' [Y/n]' } else { $mark = ' [y/N]' }
  $a = "$(Read-Host ($Question + $mark))".Trim().ToLower()
  if (-not $a) { return $Default }
  return ($a -match '^(y|ㅛ|네|예|응)')
}

function Find-Smi {
  $c = Get-Command nvidia-smi -ErrorAction SilentlyContinue
  if ($c) { return $c.Source }
  if ($env:ProgramFiles) {
    $p = Join-Path $env:ProgramFiles 'NVIDIA Corporation\NVSMI\nvidia-smi.exe'
    if (Test-Path $p) { return $p }
  }
  return ''
}

# 가장 메모리가 큰 NVIDIA 카드. 없으면 $null
function Get-Card {
  $smi = Find-Smi
  if (-not $smi) { return $null }
  $inv = [Globalization.CultureInfo]::InvariantCulture
  $old = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try {
    $rows = @(& $smi '--query-gpu=name,memory.total,compute_cap' '--format=csv,noheader,nounits' 2>$null | ForEach-Object { "$_" })
    $head = @(& $smi 2>$null | ForEach-Object { "$_" }) -join "`n"
  } finally { $ErrorActionPreference = $old }
  $best = $null
  foreach ($r in $rows) {
    $p = $r -split ',\s*'
    if ($p.Count -lt 2) { continue }
    $mem = 0.0
    if (-not [double]::TryParse($p[1].Trim(), [Globalization.NumberStyles]::Float, $inv, [ref]$mem)) { continue }
    $cap = 0.0
    if ($p.Count -gt 2) { [void][double]::TryParse($p[2].Trim(), [Globalization.NumberStyles]::Float, $inv, [ref]$cap) }
    $gb = [int][math]::Round($mem / 1024)
    if ((-not $best) -or ($gb -gt $best.Gb)) { $best = @{ Name = $p[0].Trim(); Gb = $gb; Cap = $cap; Cuda = 0; CudaText = '?' } }
  }
  if ($best -and $head -match 'CUDA (UMD )?Version:\s*(\d+)\.(\d+)') { $best.Cuda = [int]$Matches[2]; $best.CudaText = $Matches[2] + '.' + $Matches[3] }
  return $best
}

function Get-FreeGb {
  $base = $env:LOCALAPPDATA
  if (-not $base) { $base = $HOME }
  try { return [int][math]::Floor((New-Object IO.DriveInfo -ArgumentList ([IO.Path]::GetPathRoot($base))).AvailableFreeSpace / 1GB) } catch { return -1 }
}

function Get-RamGb {
  try { return [int][math]::Round((Get-CimInstance Win32_ComputerSystem -ErrorAction Stop).TotalPhysicalMemory / 1GB) } catch { return 0 }
}

function Rent-Hint {
  Say 'plain' '그래픽카드를 시간제로 빌려 쓰는 방법도 있습니다 (RunPod·Vast.ai, 유료):'
  Say 'plain' 'https://github.com/neuregex/freefield/blob/main/docs/cloud-gpus.md'
  Say 'plain' '받은 주소를 환경변수 FREEFIELD_URL 에 넣으면 review-reels 에서 똑같이 쓸 수 있습니다.'
}

Write-Host ''
Write-Host 'freefield 설치 — 내 그래픽카드로 배경음악·효과음 만들기, 사진 선명하게 키우기, 누끼' -ForegroundColor White

if ($Undo) {
  foreach ($k in 'FREEFIELD_IMAGE', 'FREEFIELD_LAUNCHER_REF') { [Environment]::SetEnvironmentVariable($k, $null, 'User') }
  Say 'ok' '고정 설정을 지웠습니다. 다음에 켜면 freefield 가 최신 버전으로 바뀝니다.'
  exit 0
}

# ---------------------------------------------------------------- 1. 이 PC 에서 되는지
Say 'step' '1. 이 PC 확인'
if ($env:PROCESSOR_ARCHITECTURE -eq 'ARM64') {
  Say 'bad' 'Arm 방식 Windows PC 에서는 freefield 가 돌지 않습니다 (일반 x64 PC 용입니다).'
  exit 1
}
$card = Get-Card
if (-not $card) {
  Say 'bad' 'NVIDIA 그래픽카드를 찾지 못했습니다. freefield 는 NVIDIA RTX 20 시리즈 이상이 필요합니다.'
  Rent-Hint
  exit 1
}
if (($card.Cap -gt 0 -and $card.Cap -lt 7.5) -or $card.Gb -lt 8) {
  Say 'bad' ('{0} ({1}GB) 로는 부족합니다. NVIDIA RTX 20 시리즈 이상, 그래픽 메모리 8GB 이상이 필요합니다.' -f $card.Name, $card.Gb)
  Rent-Hint
  exit 1
}
Say 'ok' ('그래픽카드: {0}, 메모리 {1}GB' -f $card.Name, $card.Gb)
if ($card.Cuda -gt 0 -and $card.Cuda -lt 13) {
  Say 'bad' ('그래픽 드라이버가 오래됐습니다 (CUDA {0}, 13 이상 필요). NVIDIA 앱이나 https://www.nvidia.com/drivers 에서 580 이상으로 업데이트한 뒤 다시 실행하세요.' -f $card.CudaText)
  exit 1
}
$ram = Get-RamGb                              # 0 = 알 수 없음
if ($ram -gt 0) { Say 'ok' ('메모리(RAM): {0}GB' -f $ram) }

# freefield 가 카드 크기별로 재어 둔 결과(docs/vram-map.json)를 따른다. Ram = 도는 동안 쓰는 메모리(GB).
# 카메라 움직임의 전체 버전은 8·12·16GB 카드에서 메모리 부족으로 실패하고, 작은 버전(-lite)은 모두 된다.
$packs = @(@{ Id = 'upscale'; Gb = 5.1; Ram = 12; What = '사진 선명하게 키우기 · 누끼'; Lic = 'Apache-2.0 · MIT' })
if ($card.Gb -ge 23) {
  $audio = @{ Id = 'audio'; Gb = 29.3; Ram = 26; What = '배경음악 · 효과음'; Lic = 'MiniMax-Music3 · Stable Audio 커뮤니티 허가' }
  $camera = @{ Id = 'video-wan-camera'; Gb = 40.1; Ram = 42; What = '멈춘 사진에 카메라 움직임'; Lic = 'Apache-2.0' }
} else {
  $audio = @{ Id = 'audio-lite'; Gb = 26.0; Ram = 26; What = '배경음악 · 효과음'; Lic = 'MiniMax-Music3 · Stable Audio 커뮤니티 허가' }
  $camera = @{ Id = 'video-wan-camera-lite'; Gb = 27.6; Ram = 38; What = '멈춘 사진에 카메라 움직임'; Lic = 'Apache-2.0' }
}
if ($ram -gt 0 -and $ram -lt 24) { Say 'warn' '배경음악 · 효과음은 메모리 32GB 이상이 필요해 뺐습니다. 사진 기능만 설치합니다.' } else { $packs += $audio }

# ---------------------------------------------------------------- 2. 받을 것
Say 'step' '2. 받을 것 (한 번만)'
if (-not $Move -and -not $CheckOnly -and ($ram -eq 0 -or $ram -ge 48)) { $Move = Ask ("  '멈춘 사진에 카메라 움직임' 도 받을까요? (+{0:N0}GB)" -f $camera.Gb) $false }
if ($ram -gt 0 -and $ram -lt 48) {
  $k = 'plain'
  if ($Move) { $k = 'warn' }
  Say $k ('카메라 움직임은 메모리 48GB 이상에서 제대로 됩니다 (이 PC 는 {0}GB).' -f $ram)
}
if ($Move) { $packs += $camera }
$total = 0.0
foreach ($p in $packs) {
  $total += $p.Gb
  Say 'plain' ('{0,5:N1}GB  {1}  [{2}]' -f $p.Gb, $p.What, $p.Lic)
}
$ramNeed = ($packs | ForEach-Object { $_.Ram } | Measure-Object -Maximum).Maximum
if ($ram -gt 0 -and $ram / 2 -lt $ramNeed) {
  $give = [int][math]::Min($ramNeed, $ram - 6)
  Say 'warn' ('도커는 메모리의 절반({0}GB)만 쓰도록 되어 있습니다. 만드는 중에 freefield 가 꺼지면 늘려 주세요:' -f [int]($ram / 2))
  Say 'plain' ('%UserProfile%\.wslconfig 파일에 [wsl2] 와 memory={0}GB 두 줄을 적고, 명령 창에서 wsl --shutdown 을 실행' -f $give)
}
$need = [int][math]::Ceiling($total + $ImageGb)
Say 'plain' ('프로그램까지 모두 약 {0}GB 가 필요합니다.' -f $need)
if ($packs -contains $audio) {
  Say 'plain' '음악(MiniMax-Music3)은 인스타에 올릴 때 AI 로 만들었다고 표시해야 합니다.'
  Say 'plain' '효과음(Stable Audio 3)은 연 매출 100만 달러가 넘는 회사면 따로 허가를 받아야 합니다.'
}
$free = Get-FreeGb
if ($free -ge 0 -and $free -lt $need) {
  Say 'bad' ('디스크 빈 공간이 {0}GB 입니다. {1}GB 이상 비운 뒤 다시 실행하세요.' -f $free, $need)
  exit 1
}
if ($free -ge 0) { Say 'ok' ('디스크 빈 공간: {0}GB' -f $free) }
$ids = ($packs | ForEach-Object { $_.Id }) -join ','
if ($CheckOnly) {
  Write-Host ''
  Say 'ok' ('이 PC 에서 쓸 수 있습니다. 설치하려면 install_freefield.bat 을 실행하세요. (묶음: {0})' -f $ids)
  exit 0
}
Write-Host ''
if (-not (Ask '  설치할까요? (Docker Desktop 이 없으면 이어서 설치를 도와줍니다)' $true)) { Say 'plain' '그만뒀습니다.'; exit 0 }

# ---------------------------------------------------------------- 3. 공식 실행 파일을 검토한 버전 그대로
Say 'step' '3. freefield 실행 파일 받기'
$file = Join-Path ([IO.Path]::GetTempPath()) 'freefield_start.ps1'
Invoke-WebRequest -Uri "https://raw.githubusercontent.com/neuregex/freefield/$Ref/start.ps1" -OutFile $file -UseBasicParsing
$got = (Get-FileHash -Path $file -Algorithm SHA256).Hash.ToLower()
if ($got -ne $LauncherSha) {
  Remove-Item $file -Force
  Say 'bad' '받은 파일이 검토한 것과 다릅니다. 안전을 위해 실행하지 않고 지웠습니다.'
  exit 1
}
Say 'ok' '검토한 파일과 같습니다'

# 바탕화면 아이콘으로 다시 켤 때도 같은 버전이 켜지게 이 사용자 계정에 적어 둔다 (-Undo 로 지움)
$env:FREEFIELD_IMAGE = $Image
$env:FREEFIELD_LAUNCHER_REF = $Ref
$env:FREEFIELD_PACKS = $ids
foreach ($k in 'FREEFIELD_IMAGE', 'FREEFIELD_LAUNCHER_REF') { [Environment]::SetEnvironmentVariable($k, [Environment]::GetEnvironmentVariable($k), 'User') }

Say 'step' '4. 켜기 (여기부터는 freefield 의 영어 안내가 나옵니다)'
Say 'plain' '브라우저에 화면이 열리면 성공입니다. 모델은 뒤에서 계속 받습니다.'
Say 'plain' '쓰는 동안 이 창을 닫지 마세요. 확인: python -m reels.freefield status'
Write-Host ''
$shell = (Get-Process -Id $PID).Path
& $shell -NoProfile -ExecutionPolicy Bypass -File $file
exit $LASTEXITCODE
