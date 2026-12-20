// Render a private review clip from verified files, or use --smoke for a tone-only test.
import { chromium } from "playwright";
import { readFile, writeFile } from "node:fs/promises";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const root = new URL("../../.local/", import.meta.url);
const backend = new URL("../../backend/", import.meta.url);
const mode = process.argv[2];
assert.ok(["--smoke", "--export"].includes(mode));
const live = mode === "--export";
if (live) {
  execFileSync(fileURLToPath(new URL(".venv/Scripts/python.exe", backend)),
    ["-X", "utf8", "-m", "app.media_batch", "--export"],
    {cwd: fileURLToPath(backend), stdio: "inherit"});
}
const board = await readFile(new URL("p0611-input/board.png", root), "base64");
const audio = live ? await readFile(new URL("p0611/lesson.wav", root), "base64") : null;
const captions = live ? (await readFile(new URL("p0611/lesson.vtt", root), "utf8"))
  .trim().split("\n\n").slice(1).map(cue => cue.split("\n")[1]) : ["测试音 A", "测试音 B"];
const audit = live ? JSON.parse(await readFile(new URL("p0611/audit.json", root), "utf8"))
                   : {duration_ms: 2400, missing_voice: [["voice", 0, 1200]]};
const split = audit.missing_voice[0][2] / 1000;
const duration = audit.duration_ms / 1000;
assert.equal(captions.length, 2);
assert.ok(split > 0.4 && duration > split + 0.4 && duration <= 24);
const browser = await chromium.launch({channel:"msedge"});
try {
  const page = await browser.newPage({offline:true});
  const result = await page.evaluate(async ({board, audio, captions, split, duration}) => {
    const image = new Image();
    image.src = "data:image/png;base64," + board;
    await image.decode();
    const canvas = document.createElement("canvas");
    canvas.width = 1200;
    canvas.height = 768;
    const ctx = canvas.getContext("2d");
    function draw(index) {
      ctx.drawImage(image, 0, 0);
      if (audio) {
        ctx.fillStyle = "#143d43";
        ctx.font = "24px Microsoft YaHei";
        ctx.textAlign = "left";
        ctx.fillText("合成讲解 · 校对样片", 398, 85);
      }
      ctx.fillStyle = index === 0 ? "#143d43" : "#174e72";
      ctx.fillRect(0, 675, canvas.width, 93);
      ctx.font = "36px Microsoft YaHei";
      ctx.fillStyle = "white";
      ctx.textAlign = "center";
      ctx.fillText(captions[index], 600, 735);
    }
    draw(0);
    const sound = new AudioContext();
    await sound.resume();
    const dest = sound.createMediaStreamDestination();
    const src = audio ? sound.createBufferSource() : sound.createOscillator();
    if (audio) {
      src.buffer = await sound.decodeAudioData(Uint8Array.from(atob(audio), c => c.charCodeAt(0)).buffer);
      if (Math.abs(src.buffer.duration-duration) > 0.002) throw Error("WAV duration");
    }
    src.connect(dest);
    const stream = canvas.captureStream(20);
    stream.addTrack(dest.stream.getAudioTracks()[0]);
    const chunks = [];
    const recorder = new MediaRecorder(stream, {mimeType:"video/webm;codecs=vp8,opus"});
    const done = new Promise((resolve, reject) => {
      recorder.onstop = resolve;
      recorder.onerror = reject;
      recorder.ondataavailable = e => chunks.push(e.data);
    });
    const ended = new Promise(resolve => {src.onended = resolve;});
    recorder.start();
    const start = sound.currentTime;
    const timer = setInterval(() => draw(Number(sound.currentTime - start >= split)), 40);
    src.start();
    if (!audio) src.stop(start + duration);
    await ended;
    clearInterval(timer);
    recorder.stop();
    await done;
    stream.getTracks().forEach(t => t.stop());
    const blob = new Blob(chunks, {type:recorder.mimeType});
    const decoded = await sound.decodeAudioData(await blob.arrayBuffer());
    const samples = decoded.getChannelData(0);
    const voiced = [samples.slice(0, split*decoded.sampleRate), samples.slice(split*decoded.sampleRate)]
      .map(data => data.some(v => Math.abs(v) > 0.005));
    await sound.close();
    const video = document.createElement("video");
    video.muted = true;
    video.src = URL.createObjectURL(blob);
    const capture = document.createElement("canvas").getContext("2d");
    const colors = new Set();
    const playback = new Promise((resolve, reject) => {
      video.onended = resolve;
      video.onerror = reject;
      const sample = () => {
        capture.drawImage(video, 10, 700, 4, 4, 0, 0, 4, 4);
        colors.add(capture.getImageData(0, 0, 1, 1).data[2] > 90 ? 1 : 0);
        if (!video.ended) video.requestVideoFrameCallback(sample);
      };
      video.requestVideoFrameCallback(sample);
    });
    await video.play();
    await playback;
    const data = await new Promise(resolve => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result.split(";base64,")[1]);
      reader.readAsDataURL(blob);
    });
    return {data, bytes:blob.size, voiced, colors:[...colors], seconds:decoded.duration,
            size:[video.videoWidth,video.videoHeight]};
  }, {board, audio, captions, split, duration});
  const {data, voiced, colors, seconds, size} = result;
  assert.deepEqual(size, [1200,768]);
  assert.deepEqual(voiced, [true,true]);
  assert.deepEqual(colors, [0,1]);
  assert.ok(Math.abs(seconds-duration) < 0.25);
  const bytes = Buffer.from(data, "base64");
  assert.equal(bytes.length, result.bytes);
  assert.equal(bytes.readUInt32BE(0), 0x1a45dfa3);
  if (live) {
    const file = new URL("p0611/lesson.webm", root);
    await writeFile(file, bytes, {flag:"wx"});
    assert.ok(bytes.equals(await readFile(file)));
  }
  console.log({mode, seconds, size, voiced, colors});
} finally {
  await browser.close();
}
