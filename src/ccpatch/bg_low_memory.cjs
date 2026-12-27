// Match the source patch's trim + Number, including prefixed integers,
// signed zero, fractions and exponents. No locale-dependent libc parsing.
const text = process.env.CC_BG_LOW_MEM_MB?.trim();
const mb = Number(text);
if (text && Number.isFinite(mb)) {
  if (process.argv[2] === "darwin") {
    process.stdout.write(mb > 0 ? "pressure" : "disabled");
  } else {
    const bits = Buffer.alloc(8);
    bits.writeDoubleBE(mb);
    process.stdout.write(bits.toString("hex"));
  }
}
