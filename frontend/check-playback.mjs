// Measure decoded remote audio, excluding the candidate microphone. A silent
// WebRTC track may advance currentTime even when no speech has been played.
import assert from "node:assert/strict";

export async function checkFollowup(page, afterSpeech) {
  const result = await page.evaluate(async (afterSpeech) => {
    const audio = document.querySelector("audio");
    if (!audio?.srcObject) throw new Error("No remote interview audio");
    const ctx = new AudioContext();
    await ctx.resume();
    const source = ctx.createMediaStreamSource(audio.srcObject);
    const meter = ctx.createAnalyser();
    meter.fftSize = 2048;
    source.connect(meter);
    const samples = new Float32Array(meter.fftSize);
    let voiced = 0,
      early = false,
      peak = 0;
    const start = performance.now();
    try {
      while (performance.now() - start < 22000) {
        await new Promise((r) => setTimeout(r, 50));
        meter.getFloatTimeDomainData(samples);
        const rms = Math.sqrt(
          samples.reduce((sum, x) => sum + x * x, 0) / samples.length,
        );
        peak = Math.max(rms, peak);
        if (rms > 0.004 && !audio.paused && !audio.muted && audio.volume > 0)
          voiced++;
        const status = document.querySelector(".poster.live p")?.innerText;
        if (status === afterSpeech) {
          early = voiced < 20;
          break;
        }
        if (!status) break;
      }
      return {
        voiced,
        peak,
        early,
        elapsed: Math.round(performance.now() - start),
      };
    } finally {
      source.disconnect();
      await ctx.close();
    }
  }, afterSpeech);
  console.log("Follow-up remote audio", result);
  assert(
    result.voiced >= 20 && !result.early,
    "Follow-up was silent or cut off",
  );
  await page.getByText(afterSpeech, { exact: true }).waitFor({ timeout: 4000 });
}
