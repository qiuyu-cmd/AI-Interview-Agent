$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Speech
$reader = [System.IO.StreamReader]::new([Console]::OpenStandardInput(),[Text.Encoding]::UTF8)
$speech = [System.Speech.Synthesis.SpeechSynthesizer]::new()
try {
    $zh = $speech.GetInstalledVoices() | Where-Object {$_.VoiceInfo.Culture.Name -eq 'zh-CN'} | Select-Object -First 1
    if (-not $zh) {throw 'Chinese speech voice missing'}
    $speech.SelectVoice($zh.VoiceInfo.Name)
    $speech.Rate=1
    $output = [Console]::OpenStandardOutput()
    $format = [System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(16000,[System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,[System.Speech.AudioFormat.AudioChannel]::Mono)
    $memory=[System.IO.MemoryStream]::new()
    $speech.SetOutputToAudioStream($memory,$format)
    $speech.Speak($reader.ReadToEnd())
    $bytes=$memory.ToArray()
    $output.Write($bytes,0,$bytes.Length)
} finally { $speech.Dispose() }
