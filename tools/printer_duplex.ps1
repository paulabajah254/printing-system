param(
    [Parameter(Mandatory = $true)][string]$Printer,
    [Parameter(Mandatory = $true)][ValidateSet('simplex', 'duplexlong')][string]$Mode,
    [string]$Paper = 'A4',
    [ValidateSet('landscape', 'portrait')][string]$Orientation = 'landscape'
)

$ErrorActionPreference = 'Stop'

$duplexing = if ($Mode -eq 'duplexlong') { 'TwoSidedLongEdge' } else { 'OneSided' }
$kmValue = if ($Mode -eq 'duplexlong') { 'ns0000:_2Sided' } else { 'ns0000:_1Sided' }
$pskOrientation = "psk:$($Orientation.Substring(0,1).ToUpper() + $Orientation.Substring(1))"

# Konica Minolta drivers ignore the per-job orientation / paper / sides that
# SumatraPDF sends and use the printer's saved defaults instead. So before every
# print run we force the saved defaults to the right paper, orientation and sides.
Set-PrintConfiguration -PrinterName $Printer -PaperSize $Paper -DuplexingMode $duplexing

$config = Get-PrintConfiguration -PrinterName $Printer
$xml = [xml]$config.PrintTicketXML

foreach ($feature in @($xml.PrintTicket.Feature)) {
    switch ($feature.name) {
        'psk:PageOrientation' { $feature.Option.name = $pskOrientation }
        'ns0000:DocumentKMDuplex' { $feature.Option.name = $kmValue }
    }
}

Set-PrintConfiguration -PrinterName $Printer -PrintTicketXml $xml.OuterXml
Write-Output 'ok'
