# Book.ps1 - book now (same as Online-Buchung > Kommen/Gehen > Buchen). Used by BookIn.ps1 / BookOut.ps1.
# Input:  -Art 1 (Kommen) or 2 (Gehen)
# Output: today's Buchungen after booking (same object as Buchungen.ps1).
# Throws if the page is not as expected, or if Prime Web did not record the booking.
param([Parameter(Mandatory)][ValidateSet("1", "2")][string]$Art)

$Url = "https://gleitzeit.bs.dlr.de/primeweb/BuchenOnline.jsp"
$want = $Art -eq "1"                      # booked in afterwards?
$session = & "$PSScriptRoot\Login.ps1"

# The form's hidden fields (your person ID among them), read from the HTML itself:
# the page writes <INPUT ...> in upper case, which -UseBasicParsing's InputFields misses.
$html = (Invoke-WebRequest $Url -WebSession $session -UseBasicParsing).Content
$form = @{}
foreach ($tag in [regex]::Matches($html, '(?is)<input\b[^>]*>').Value) {
    if ($tag -notmatch '(?i)\btype\s*=\s*["'']?hidden') { continue }
    $name  = [regex]::Match($tag, '(?i)\bname\s*=\s*["'']?([^"''\s>]+)').Groups[1].Value
    $value = [regex]::Match($tag, '(?i)\bvalue\s*=\s*(?:"([^"]*)"|''([^'']*)''|([^\s>]*))')
    if ($name) { $form[$name] = ($value.Groups[1].Value + $value.Groups[2].Value + $value.Groups[3].Value) }
}
if (-not $form.ID) { throw "Booking page without the hidden ID field: not booked (fields: $($form.Keys -join ', '))" }

# Spring Security's CSRF token: the page's <meta name="_csrf">, which its script adds to the form on
# submit as a hidden field (named by <meta name="_csrf_parameter">). Without it: "nicht genügend Rechte".
function Get-Meta($name) { [regex]::Match($html, "(?i)<meta\s+name=`"$name`"\s+content=`"([^`"]*)`"").Groups[1].Value }
$csrf = Get-Meta "_csrf"; $csrfParam = Get-Meta "_csrf_parameter"; $csrfHeader = Get-Meta "_csrf_header"
if (-not $csrf -or -not $csrfParam) { throw "Booking page without its CSRF token: not booked" }
$form[$csrfParam] = $csrf
$headers = @{ Referer = $Url; Origin = "https://gleitzeit.bs.dlr.de" }
if ($csrfHeader) { $headers[$csrfHeader] = $csrf }

$form.COMMAND = "START"   # = click "Buchen"
$form.ZEIT    = "0"       # = current time
$form.ART     = $Art

Invoke-WebRequest $Url -Method Post -Body $form -Headers $headers -WebSession $session -UseBasicParsing | Out-Null

$after = & "$PSScriptRoot\Buchungen.ps1"
if ($after.Eingebucht -ne $want) {
    throw "Prime Web did not record the booking: still booked $(if ($after.Eingebucht) { 'in' } else { 'out' })"
}
$after
