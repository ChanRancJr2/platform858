# Windows built-in offline Chinese speech voice. Takes UTF-8 source text from a file.
param([Parameter(Mandatory)][string]$InputText,[Parameter(Mandatory)][string]$OutputWave)
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Speech
$tts = [System.Speech.Synthesis.SpeechSynthesizer]::new()
try {
    $voice = $tts.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.Name -eq "zh-CN" } | Select-Object -First 1
    if (-not $voice){throw 'No installed zh-CN voice'}
    $tts.SelectVoice($voice.VoiceInfo.Name)
    $tts.Rate = 0
    $fmt = [System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
    $tts.SetOutputToWaveFile($OutputWave,$fmt)
    $tts.Speak([IO.File]::ReadAllText($InputText, [Text.Encoding]::UTF8))
} finally {
    $tts.Dispose()
}
