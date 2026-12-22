# Buchungen.ps1 - read one day from the Buchungen page (read-only).
# Input:  -Datum "dd.MM." (default: today; the page covers this and last month)
# Output: object with
#   Datum       "15.12."
#   Eingebucht  $true if the last Kommen of the day has no Gehen yet
#   Buchungen   list of @{ Kommen = "09:51/VK"; Gehen = "16:15" }
#   Tagessaldo  "-1:45"
#   Sollzeit    "7:48"; "0:00" on weekends
#   Abwesenheit "GT Erholungsurlaub" (GT whole day, VM morning, NM afternoon), or $null
#   Feiertag    $true on a public holiday
param($Datum = (Get-Date).ToString("dd.MM."))

$session = & "$PSScriptRoot\Login.ps1"
$html = (Invoke-WebRequest "https://gleitzeit.bs.dlr.de/primeweb/PersoBuchungen.jsp" -WebSession $session -UseBasicParsing).Content

# Text of the table cell whose title starts with $title
function Get-Cell($row, $title) {
    $m = [regex]::Match($row, "(?is)<td[^>]*title=`"$title[^`"]*`"[^>]*>(.*?)</td>")
    ($m.Groups[1].Value -replace '<[^>]+>', '' -replace '&nbsp;', ' ').Trim()
}

$buchungen = @(); $saldo = $null; $soll = $null; $abwesend = $null; $feiertag = $false
foreach ($row in [regex]::Matches($html, '(?is)<tr[^>]*>.*?</tr>').Value) {
    if ($row -notmatch ">$([regex]::Escape($Datum))<") { continue }   # only rows of this day
    $kommen = Get-Cell $row 'Kommenzeit'
    $gehen  = Get-Cell $row 'Gehenzeit'
    if ($kommen -match '\d:\d\d' -or $gehen -match '\d:\d\d') {
        $buchungen += [pscustomobject]@{ Kommen = $kommen; Gehen = $gehen }
    }
    $s = Get-Cell $row 'Tagessaldo'; if ($s) { $saldo = $s }
    $s = Get-Cell $row 'Tagessollzeit'; if ($s) { $soll = $s }
    $s = Get-Cell $row 'GT=Ganzer Tag'; if ($s) { $abwesend = $s }      # in place of Kommen / Gehen
    if ((Get-Cell $row '\*\* gel') -eq '*') { $feiertag = $true }       # the marks column: * = Feiertag
}

$letzte = $buchungen | Select-Object -Last 1
[pscustomobject]@{
    Datum      = $Datum
    Eingebucht = [bool]($letzte -and $letzte.Kommen -match '\d:\d\d' -and $letzte.Gehen -notmatch '\d:\d\d')
    Buchungen  = $buchungen
    Tagessaldo = $saldo
    Sollzeit   = $soll
    Abwesenheit = $abwesend
    Feiertag   = $feiertag
}
