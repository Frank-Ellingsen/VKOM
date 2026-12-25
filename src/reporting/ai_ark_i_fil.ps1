# Kalles av ai_ark_i_fil.py. Kopierer AI-arket inn i en kopi av hver arbeidsbok med Excel, så slicere og grafer beholdes.
# Bruker en egen Excel-prosess og lukker bare den. Originalene åpnes aldri her.
param([Parameter(Mandatory)][string]$Jobbfil)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$jobber = Get-Content -LiteralPath $Jobbfil -Raw -Encoding UTF8 | ConvertFrom-Json
$excel = $null
$kode = 0
try {
    $excel = New-Object -ComObject Excel.Application
    $excel.Visible = $false
    $excel.DisplayAlerts = $false
    $excel.EnableEvents = $false
    foreach ($jobb in $jobber) {
        $bok = $excel.Workbooks.Open($jobb.bok, 0)
        $kilde = $excel.Workbooks.Open($jobb.ark, 0, $true)
        foreach ($ark in @($bok.Worksheets)) { if ($ark.Name -eq $jobb.navn) { [void]$ark.Delete() } }
        $aktivt = $bok.ActiveSheet
        $siste = $bok.Sheets.Item($bok.Sheets.Count)
        $kilde.Worksheets.Item($jobb.navn).Copy([Type]::Missing, $siste)
        $kilde.Close($false)
        $lenker = $bok.LinkSources(1)
        if ($lenker) { throw "Arbeidsboken fikk eksterne lenker: $($lenker -join ', ')" }
        $aktivt.Activate()
        $bok.Save()
        $bok.Close($false)
    }
} catch {
    [Console]::Error.WriteLine($_.Exception.Message + ' (linje ' + $_.InvocationInfo.ScriptLineNumber + ')')
    $kode = 1
} finally {
    if ($excel) {
        foreach ($b in @($excel.Workbooks)) { $b.Close($false) }
        $excel.Quit()
        [void][Runtime.InteropServices.Marshal]::ReleaseComObject($excel)
    }
}
[GC]::Collect(); [GC]::WaitForPendingFinalizers()
exit $kode
