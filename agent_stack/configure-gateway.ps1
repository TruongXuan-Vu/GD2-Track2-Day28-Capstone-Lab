param(
    [string]$Gateway = 'http://127.0.0.1:28108'
)

$ErrorActionPreference = 'Stop'
if (([uri]$Gateway).Host -notin @('127.0.0.1', 'localhost')) {
    throw 'Use the local gateway URL for this development script.'
}

$envPath = Join-Path (Split-Path -Parent $PSScriptRoot) '.env'

function Read-Setting([string]$Name) {
    $line = Select-String -LiteralPath $envPath -Pattern ('^' + $Name + '=') |
        Select-Object -Last 1
    if ($line) { $line.Line.Substring($Name.Length + 1) }
}

function Invoke-Gateway([string]$Path, [hashtable]$Payload) {
    $request = @{
        Uri = "$Gateway$Path"
        Headers = @{ Authorization = "Bearer $masterKey" }
        TimeoutSec = 15
    }
    if ($Payload) {
        $request.Method = 'Post'
        $request.ContentType = 'application/json'
        $request.Body = $Payload | ConvertTo-Json -Depth 10 -Compress
    }
    try {
        Invoke-RestMethod @request
    } catch {
        $status = if ($_.Exception.Response) { [int]$_.Exception.Response.StatusCode } else { 'unavailable' }
        throw "Gateway $Path failed. HTTP $status."
    }
}

$masterKey = Read-Setting 'LITELLM_MASTER_KEY'
if (-not $masterKey) { throw 'LITELLM_MASTER_KEY is missing from .env.' }

$servers = Invoke-Gateway '/v1/mcp/server'
$serverIds = @{}
foreach ($server in $servers) {
    if ($server.server_name -and $server.server_id) {
        $serverIds[$server.server_name] = $server.server_id
    }
}
foreach ($name in 'mcp_data', 'mcp_knowledge', 'mcp_actions') {
    if (-not $serverIds.ContainsKey($name)) { throw "Gateway MCP server $name is unavailable." }
}

$agent = Read-Setting 'AGENT_LITELLM_API_KEY'
$research = Read-Setting 'RESEARCH_LITELLM_API_KEY'
if (-not $agent -or -not $research) { throw 'The Agent and Research virtual keys are required.' }
$null = Invoke-Gateway '/key/update' @{
    key = $agent
    object_permission = @{
        mcp_servers = @($serverIds.mcp_data, $serverIds.mcp_knowledge, $serverIds.mcp_actions)
    }
}
$null = Invoke-Gateway '/key/update' @{
    key = $research
    object_permission = @{ mcp_servers = @($serverIds.mcp_knowledge) }
}
Write-Output 'Configured MCP grants for Agent and Research.'

foreach ($name in 'PIPELINE_EMBED_API_KEY', 'KNOWLEDGE_EMBED_API_KEY') {
    if (Read-Setting $name) { continue }
    $keyAlias = if ($name -eq 'PIPELINE_EMBED_API_KEY') { 'pipeline-embed' } else { 'knowledge-embed' }
    $response = Invoke-Gateway '/key/generate' @{ key_alias = $keyAlias; models = @('embed') }
    if ($response.key -notmatch '^sk-[a-zA-Z0-9_-]+$') { throw "Gateway did not issue a key for $keyAlias." }
    $lines = Get-Content -LiteralPath $envPath | Where-Object { $_ -notmatch ('^' + $name + '=') }
    Set-Content -LiteralPath $envPath -Encoding utf8 -Value @($lines + "$name=$($response.key)")
    Write-Output "Stored a local $keyAlias virtual key."
}
