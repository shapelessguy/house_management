# BookIn.ps1 - book KOMMEN now (same as Online-Buchung > Kommen > Buchen).
# Output: today's Buchungen after booking (same object as Buchungen.ps1), Eingebucht = $true.
# Throws if Prime Web did not record it.
& "$PSScriptRoot\Book.ps1" -Art 1
