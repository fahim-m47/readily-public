import { fragmentShader, vertexShader } from "./shaders";

// The uniform locations `draw` sets, by the names the fragment shader gives them.
interface OrbUniforms {
  resolution: WebGLUniformLocation | null;
  time: WebGLUniformLocation | null;
  clock: WebGLUniformLocation | null;
  seed: WebGLUniformLocation | null;
  complexity: WebGLUniformLocation | null;
  level: WebGLUniformLocation | null;
  energy: WebGLUniformLocation | null;
  colors: WebGLUniformLocation | null;
}

export interface OrbProgram {
  program: WebGLProgram;
  buffer: WebGLBuffer;
  uniforms: OrbUniforms;
}

function compile(gl: WebGLRenderingContext, type: number, source: string) {
  const shader = gl.createShader(type);
  if (!shader) throw new Error("Could not allocate an orb shader");
  gl.shaderSource(shader, source);
  gl.compileShader(shader);
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
    const message = gl.getShaderInfoLog(shader) ?? "no log";
    gl.deleteShader(shader);
    throw new Error(`Orb shader compilation failed: ${message}`);
  }
  return shader;
}

// Builds the orb's program, a full-canvas quad and the uniform locations on
// `gl`, and leaves them bound. Throws, having freed what it made, when the
// shaders do not build or the context has been lost.
export function buildProgram(gl: WebGLRenderingContext): OrbProgram {
  const vertex = compile(gl, gl.VERTEX_SHADER, vertexShader);
  let fragment: WebGLShader;
  try { fragment = compile(gl, gl.FRAGMENT_SHADER, fragmentShader); }
  catch (error) { gl.deleteShader(vertex); throw error; }
  const program = gl.createProgram();
  if (gl.isContextLost()) {
    gl.deleteShader(vertex);
    gl.deleteShader(fragment);
    throw new Error("Could not allocate an orb program");
  }
  gl.attachShader(program, vertex);
  gl.attachShader(program, fragment);
  gl.linkProgram(program);
  gl.deleteShader(vertex);
  gl.deleteShader(fragment);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
    const message = gl.getProgramInfoLog(program) ?? "no log";
    gl.deleteProgram(program);
    throw new Error(`Orb shader link failed: ${message}`);
  }
  const buffer = gl.createBuffer();
  if (gl.isContextLost()) { gl.deleteProgram(program); throw new Error("Could not allocate an orb buffer"); }
  gl.useProgram(program);
  gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1,-1, 1,-1, -1,1, -1,1, 1,-1, 1,1]), gl.STATIC_DRAW);
  const position = gl.getAttribLocation(program, "position");
  gl.enableVertexAttribArray(position);
  gl.vertexAttribPointer(position, 2, gl.FLOAT, false, 0, 0);
  const locate = (name: string) => gl.getUniformLocation(program, name);
  const uniforms = {
    resolution: locate("resolution"),
    time: locate("time"),
    clock: locate("clock"),
    seed: locate("seed"),
    complexity: locate("complexity"),
    level: locate("level"),
    energy: locate("energy"),
    colors: locate("colors[0]"),
  };
  return { program, buffer, uniforms };
}
