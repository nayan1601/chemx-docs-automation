# ZeptoMail Email Setup for ChemX

ZeptoMail is Zoho's transactional email service. It is the recommended way to
send dispatch packets from ChemX because it avoids the app-password / data-center
/ alias problems of regular Zoho Mail SMTP. It uses a dedicated **send token**
instead of a mailbox password.

You only do Part A + Part B once. After that, the "Email this dispatch packet"
button just works.

------------------------------------------------------------------------
## Part A - Set up ZeptoMail (in a web browser)
------------------------------------------------------------------------

### 1. Open ZeptoMail
Go to https://www.zoho.in/zeptomail/  (use .in - the India data center)
Sign in with your existing Zoho login.

### 2. Add your domain
Domains -> Add Domain -> enter:  chemx.co.in
ZeptoMail shows you DNS records to add (SPF, DKIM, and a verification TXT).

### 3. Add the DNS records for chemx.co.in
In your DNS control panel, add each TXT record EXACTLY as ZeptoMail shows.

  IMPORTANT about SPF: you already use Zoho Mail, so you probably already have
  an SPF record like:
        v=spf1 include:zoho.in ~all
  Do NOT add a second SPF record. MERGE ZeptoMail's include into the existing
  one, e.g.:
        v=spf1 include:zoho.in include:zeptomail.zoho.in ~all
  (Use whatever include value ZeptoMail tells you.)

  DKIM and the verification TXT are separate records - add them as-is.

Save. DNS can take 15 min to a couple of hours to propagate.

### 4. Verify in ZeptoMail
Back in ZeptoMail, click Verify on each record until all show green.
If it says "not found", wait 15-30 min and retry.

### 5. Create a Mail Agent + get SMTP credentials
Mail Agents -> Add Mail Agent -> name it: ChemX Dispatch
Open it -> SMTP tab. ZeptoMail shows:
    Host:     smtp.zeptomail.in
    Port:     587
    Username: emailapikey     <-- the LITERAL word, the same for everyone
    Password: <a long send-mail TOKEN>   <-- copy this, no spaces

Keep that token safe. Do NOT email it or paste it into chat.

------------------------------------------------------------------------
## Part B - Enter it in ChemX
------------------------------------------------------------------------

Sign in as admin -> Users tab -> Email (SMTP) settings.

  Provider preset : Zoho ZeptoMail (India)
  SMTP host       : smtp.zeptomail.in
  Port            : 587
  Mode            : starttls
  SMTP username   : emailapikey            (the literal word - NOT your email)
  SMTP password   : <the send token from the Mail Agent>
  From address    : info@chemx.co.in       (must be on the verified domain)
  From name       : ChemX Speciality Chemicals
  Reply-To        : (leave blank, or info@chemx.co.in)
  Always Cc       : nayan.p@chemx.co.in

Click "Save SMTP settings", then "Test connection (no email sent)".

Expected in logs/email.log:
    email: test | STARTTLS OK
    email: test | AUTH OK
    email: ===== TEST OK =====

------------------------------------------------------------------------
## Troubleshooting
------------------------------------------------------------------------

* 535 / AUTH FAILED:
    - Username must be the literal word  emailapikey  (not info@chemx.co.in)
    - Password must be the Mail Agent SEND TOKEN (not your Zoho password)
    - Make sure you copied the whole token with no spaces

* Connection times out:
    - Port 587 must use mode = starttls
    - Port 465 must use mode = ssl
    - Never mix them (587+ssl or 465+starttls will hang)

* Emails send but land in spam:
    - Domain not verified, or SPF/DKIM not propagated yet
    - Re-check the DNS records in ZeptoMail show green

* "From address not allowed":
    - The From address domain (chemx.co.in) must be the VERIFIED domain
    - info@chemx.co.in is fine once chemx.co.in is verified

------------------------------------------------------------------------
## Why ZeptoMail instead of Zoho Mail SMTP?
------------------------------------------------------------------------

Zoho Mail (the mailbox product) SMTP requires app passwords, is data-center
specific, refuses aliases/shared mailboxes, and has daily caps meant for human
email. For automated dispatch emails this caused repeated "535 Authentication
Failed" errors. ZeptoMail is purpose-built for automated/transactional email:
token-based auth, better deliverability, generous free tier (first 10,000 emails
free, then about $2.50 per 10,000). Same Zoho account.
