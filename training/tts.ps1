# Says sentences with a Windows voice and notes when each word starts. Used by build.py.
#   powershell -File tts.ps1 <sentences.json> <out folder>
# sentences.json: [{"text": "...", "voice": "Microsoft Zira Desktop", "rate": 0}, ...]
# Writes <out>/0.wav, 1.wav, ... and <out>/words.json: [[{"word", "start"}, ...], ...] (seconds, per sentence).
param([string]$Sentences, [string]$Out)
Add-Type -AssemblyName System.Speech
$all = @()
$i = 0
foreach ($sentence in (Get-Content -Raw -Encoding UTF8 $Sentences | ConvertFrom-Json)) {
    $voice = New-Object System.Speech.Synthesis.SpeechSynthesizer
    $voice.SelectVoice($sentence.voice)
    $voice.Rate = $sentence.rate
    $words = New-Object System.Collections.ArrayList
    $voice.add_SpeakProgress({ param($o, $e) [void]$words.Add(@{ word = $e.Text; start = $e.AudioPosition.TotalSeconds }) })
    $voice.SetOutputToWaveFile((Join-Path $Out "$i.wav"))
    $voice.Speak($sentence.text)
    $voice.Dispose()
    $all += , @($words)
    $i++
}
ConvertTo-Json -InputObject $all -Depth 5 | Set-Content -Encoding UTF8 (Join-Path $Out "words.json")
