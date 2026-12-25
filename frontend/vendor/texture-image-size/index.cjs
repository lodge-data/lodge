const { readFileSync } = require('node:fs');
const { imageSize } = require('image-size-parser');

// texture-compressor 1.0.2 calls the old default export with a file path.
// image-size 2 uses a named export and accepts bytes instead of file paths.
module.exports = (input) => imageSize(typeof input === 'string' ? readFileSync(input) : input);
