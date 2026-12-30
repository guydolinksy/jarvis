# Windows PowerShell 5.1, classic Outlook running in the current user session.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][uri]$JarvisUrl,
    [Parameter(Mandatory)][string]$Mailbox,
    [switch]$EnableOutlook,
    [switch]$Watch,
    [ValidateRange(30, 86400)][int]$IntervalSeconds = 300
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if (-not $EnableOutlook) { throw 'Outlook collection requires -EnableOutlook.' }
if (-not $JarvisUrl.IsAbsoluteUri -or $JarvisUrl.Scheme -ne 'https' -or
    $JarvisUrl.UserInfo -or $JarvisUrl.Query -or $JarvisUrl.Fragment -or
    $JarvisUrl.AbsolutePath -ne '/') { throw 'Supply only the HTTPS site origin.' }
$Mailbox = $Mailbox.Trim().ToLowerInvariant()
if ($Mailbox -notmatch '^[^@\s]+@[^@\s]+$') { throw 'Supply the email you use to sign in to the site.' }

Add-Type -AssemblyName System.Net.Http
$origin = $JarvisUrl.GetLeftPart([UriPartial]::Authority)
$endpoint = "$origin/api/v1/alfred/outlook/records"

function Get-Digest([string]$Value) {
    $hash = [Security.Cryptography.SHA256]::Create()
    try {
        $bytes = $hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($Value))
        return [BitConverter]::ToString($bytes).Replace('-', '').ToLowerInvariant()
    } finally { $hash.Dispose() }
}

function Get-Inbox($Session) {
    # Refuse delegated folders and ambiguous delivery stores.
    $storeId = $Session.DefaultStore.StoreID
    $addresses = @(foreach ($account in $Session.Accounts) {
        if ($account.DeliveryStore.StoreID -eq $storeId) {
            $account.SmtpAddress.Trim().ToLowerInvariant()
        }
    })
    if ($addresses.Count -ne 1 -or $addresses[0] -ne $Mailbox) {
        throw 'Mailbox mismatch'
    }
    $folder = $Session.GetDefaultFolder(6) # olFolderInbox
    if ($folder.StoreID -ne $storeId) { throw 'Unexpected Inbox' }
    return $folder
}

function Send-Record($Record) {
    $json = ConvertTo-Json -InputObject $Record -Depth 4 -Compress
    $body = [Net.Http.StringContent]::new($json, [Text.Encoding]::UTF8, 'application/json')
    try {
        $response = $client.PostAsync($endpoint, $body).GetAwaiter().GetResult()
        try {
            if (-not $response.IsSuccessStatusCode) {
                $script:failure = "The server rejected the upload (HTTP $([int]$response.StatusCode)). Check the Outlook token and mailbox."
                throw 'Upload rejected'
            }
            $reply = $response.Content.ReadAsStringAsync().GetAwaiter().GetResult() | ConvertFrom-Json
            if ($reply.status -isnot [string] -or $reply.status -cnotin @('accepted', 'duplicate')) {
                throw 'Missing acknowledgment'
            }
        } finally { $response.Dispose() }
    } finally { $body.Dispose() }
}

function Sync-Inbox {
    $script:failure = 'Open classic Outlook with your site sign-in email as the sole account delivering to the default store.'
    $app = [Runtime.InteropServices.Marshal]::GetActiveObject('Outlook.Application')
    $session = $app.Session
    $inbox = Get-Inbox $session
    $store = $inbox.StoreID
    $script:failure = 'Could not read the Inbox. Check Outlook permissions and restart sync.'
    $table = $inbox.GetTable()
    $count = 0
    while (-not $table.EndOfTable) {
        $row = $table.GetNextRow()
        if ($row.Item('MessageClass') -ne 'IPM.Note') { continue }
        $entry = $row.Item('EntryID')
        if (-not $entry) { throw 'Missing entry ID' }
        $id = Get-Digest "$Mailbox|$store|$entry"
        if ($seen.Contains($id)) { continue }
        $mail = $session.GetItemFromID($entry, $store)
        try {
            if ($mail.Class -ne 43 -or $mail.Parent.EntryID -ne $inbox.EntryID -or
                $mail.Parent.StoreID -ne $store -or $mail.Sent -ne $true) { continue }
            $text = ("Subject: " + $mail.Subject + "`n`n" + $mail.Body)
            if ($text.Length -gt 500000) {
                $length = 500000
                if ([char]::IsHighSurrogate($text[$length - 1])) { $length-- }
                $text = $text.Substring(0, $length)
            }
            $record = @{
                record_id = $id
                content = $text
                provenance = @{
                    mailbox = $Mailbox
                    folder = 'Inbox'
                    received_at = $mail.ReceivedTime.ToUniversalTime().ToString('o')
                    sender = [string]$mail.SenderEmailAddress
                }
            }
        } finally { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($mail) }

        $script:failure = 'Upload failed or was not acknowledged. Check your connection to the site and restart sync.'
        Send-Record $record
        $script:failure = 'Could not save local progress. Check your local application data folder.'
        $journal.WriteLine($id)
        [void]$seen.Add($id)
        $count++
        $script:failure = 'Could not read the Inbox. Check Outlook permissions and restart sync.'
    }
    Write-Host "Inbox sync complete. $count messages acknowledged."
}

$failure = 'Could not open local progress. Check for another running Outlook sync.'
$client = $journal = $token = $file = $null
try {
    $directory = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'Jarvis\Alfred\Outlook'
    [void][IO.Directory]::CreateDirectory($directory)
    $path = Join-Path $directory ((Get-Digest "$origin|$Mailbox") + '.ids')
    $file = [IO.File]::Open($path, 'OpenOrCreate', 'ReadWrite', 'None')
    $seen = [Collections.Generic.HashSet[string]]::new()
    $reader = [IO.StreamReader]::new($file, [Text.Encoding]::ASCII, $false, 4096, $true)
    try {
        while ($null -ne ($line = $reader.ReadLine())) {
            if ($line -cmatch '^[a-f0-9]{64}$') { [void]$seen.Add($line) }
        }
    } finally { $reader.Dispose() }
    $journal = [IO.StreamWriter]::new($file, [Text.Encoding]::ASCII)
    $journal.AutoFlush = $true
    $journal.WriteLine() # Separate any partial line after an interrupted write.

    $failure = 'Could not initialize the upload. Use the Outlook token from My Connections.'
    $handler = [Net.Http.HttpClientHandler]::new()
    $handler.AllowAutoRedirect = $false
    $handler.UseCookies = $false
    $client = [Net.Http.HttpClient]::new($handler)
    $client.Timeout = [TimeSpan]::FromSeconds(60)
    Write-Host "Upload existing and new Inbox mail for $Mailbox to $origin."
    $token = Read-Host 'Outlook upload token from My Connections' -AsSecureString
    $secret = [Net.NetworkCredential]::new('', $token).Password
    try {
        if ($secret -cnotmatch '^[A-Za-z0-9_-]+$') { throw 'Invalid token' }
        $client.DefaultRequestHeaders.Authorization = [Net.Http.Headers.AuthenticationHeaderValue]::new('Bearer', $secret)
    } finally { $secret = $null }

    do {
        Sync-Inbox
        if ($Watch) { Start-Sleep -Seconds $IntervalSeconds }
    } while ($Watch)
} catch {
    # Do not print COM or HTTP error details, message data or credentials.
    Write-Error -Message $failure -ErrorAction Continue
    exit 1
} finally {
    if ($client) { $client.Dispose() }
    if ($token) { $token.Dispose() }
    if ($journal) { $journal.Dispose() }
    if ($file) { $file.Dispose() }
}
