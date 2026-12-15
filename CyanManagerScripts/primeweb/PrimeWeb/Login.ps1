# Login.ps1 - log in to PrimeWeb with the current Windows account (SSO, no password).
# Output: a WebRequestSession (holds the login cookie). Throws if the login fails.

$Base = "https://gleitzeit.bs.dlr.de/primeweb"

# 1. main.jsp asks for Windows authentication; -UseDefaultCredentials answers it.
Invoke-WebRequest "$Base/main.jsp" -UseDefaultCredentials -SessionVariable session -UseBasicParsing | Out-Null

# 2. Check: the booking page only opens when logged in (otherwise an HTTP error is thrown).
Invoke-WebRequest "$Base/BuchenOnline.jsp" -WebSession $session -UseBasicParsing | Out-Null

$session
