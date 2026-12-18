// Audio thread: batches the microphone's 128-sample blocks into ~20 ms frames for the page's speech detector.
class Mic extends AudioWorkletProcessor {
  constructor() {
    super();
    this.frame = new Float32Array(Math.round(sampleRate / 50));
    this.n = 0;
  }

  process(inputs) {
    const input = inputs[0][0];
    if (!input) return true;
    for (let i = 0; i < input.length; i++) {
      this.frame[this.n++] = input[i];
      if (this.n === this.frame.length) {
        this.port.postMessage(this.frame.slice());
        this.n = 0;
      }
    }
    return true;
  }
}

registerProcessor("mic", Mic);
