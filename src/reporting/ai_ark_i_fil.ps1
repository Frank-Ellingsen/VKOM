# Kalles av ai_ark_i_fil.py. Kopierer nye ark inn i en kopi av hver arbeidsbok med Excel, så slicere og grafer beholdes.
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
        foreach ($ark in @($bok.Worksheets)) { if (@($jobb.navn) -contains $ark.Name) { [void]$ark.Delete() } }
        $aktivt = $bok.ActiveSheet
        foreach ($navn in @($jobb.navn)) {
            $siste = $bok.Sheets.Item($bok.Sheets.Count)
            $kilde.Worksheets.Item([string]$navn).Copy([Type]::Missing, $siste)
        }
        $kildefil = $kilde.FullName
        $kilde.Close($false)
        # Når et ark med grafer kopieres, blir det igjen en tom lenke til kildefilen. Grafene skal vise til sitt eget ark.
        foreach ($navn in @($jobb.navn)) {
            $ark = $bok.Worksheets.Item([string]$navn)
            for ($i = 1; $i -le $ark.ChartObjects().Count; $i++) {
                $serier = $ark.ChartObjects($i).Chart.SeriesCollection()
                for ($s = 1; $s -le $serier.Count; $s++) {
                    if (-not $serier.Item($s).Formula.StartsWith("=SERIES($navn!")) { throw "En graf i $navn viser til et annet ark" }
                }
            }
        }
        foreach ($lenke in $bok.LinkSources(1)) { if ($lenke -eq $kildefil) { $bok.BreakLink($lenke, 1) } }
        $lenker = @(foreach ($lenke in $bok.LinkSources(1)) { $lenke })
        if ($lenker.Count) { throw "Arbeidsboken fikk eksterne lenker: $($lenker -join ', ')" }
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
