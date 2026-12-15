# BookOut.ps1 - book GEHEN now (same as Online-Buchung > Gehen > Buchen).
# Output: today's Buchungen after booking (same object as Buchungen.ps1), Eingebucht = $false.
# Throws if Prime Web did not record it.
& "$PSScriptRoot\Book.ps1" -Art 2
