# Kalles av budsjettrapport_excel.py. Legger inn slicere, regner ut, kontrollerer og lagrer hver fil.
# Bruker en egen Excel-prosess og lukker bare den. Arbeidsbøker brukeren har åpne, blir ikke rørt.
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
    foreach ($jobb in $jobber) {
        $bok = $excel.Workbooks.Open($jobb.inn, 0)
        $ark = $bok.Worksheets.Item('Rapport')
        $tabell = $bok.Worksheets.Item('Data').ListObjects.Item('tData')
        $topp = $ark.Range('B8').Top
        $bunn = $ark.Range('B42').Top
        $venstre = $ark.Range('B8').Left
        $bredde = $ark.Range('B8').Width
        # Plassen fordeles etter hvor mange valg hver boks har.
        $antall = @{}
        foreach ($felt in $jobb.bokser) {
            $verdier = $tabell.ListColumns.Item($felt).DataBodyRange.Value2
            $antall[$felt] = @($verdier | Sort-Object -Unique).Count
        }
        foreach ($felt in $jobb.bokser) {
            $hoyde = [Math]::Min(34 + 21 * $antall[$felt], $bunn - $topp)
            $buffer = $bok.SlicerCaches.Add2($tabell, $felt)
            $boks = $buffer.Slicers.Add($ark, [Type]::Missing, "Boks$felt", $felt, $topp, $venstre, $bredde, $hoyde)
            $boks.Style = 'SlicerStyleDark1'
            $boks.RowHeight = 18
            $topp += $hoyde + 8
        }
        $excel.CalculateFull()
        $status = $bok.Names.Item('KontrollStatus').RefersToRange.Text
        if ($status -ne 'OK') { throw "Kontrollen feilet i $($jobb.inn): $status" }
        foreach ($navn in 'Rapport', 'Detaljer', 'Kommentarer', 'Kontroll') {
            $feil = $null
            try { $feil = $bok.Worksheets.Item($navn).UsedRange.SpecialCells(-4123, 16) } catch { }  # ingen feilceller
            if ($feil) { throw "Formelfeil i $navn!$($feil.Address())" }
        }
        $ark.Activate()
        [void]$ark.Range('B5').Select()
        $bok.SaveAs($jobb.ut, 51)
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
