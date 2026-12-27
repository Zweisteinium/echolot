// A worker that works data out beside the picture (festival.js, `beside`): functions of one of the visualizer's modules,
// one after another. Their arrays are handed over, not copied
const held = (made) => (ArrayBuffer.isView(made) ? [made.buffer] : Array.isArray(made) ? made.flatMap(held) : []);
onmessage = async ({ data: { home, jobs } }) => {
  try {
    const code = await import(home);
    for (const [key, name, ...given] of jobs) { const made = code[name](...given); postMessage({ key, made }, held(made)); }
  } catch (e) { postMessage({ failed: `${e}` }); }
};
