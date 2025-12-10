// video-worker.js
// Web Worker 用于在后台处理视频解码和渲染

let gl;
let texture;
let shaderProgram;
let canvas;

// 初始化 WebGL
function initWebGL(canvasElement, width, height) {
    canvas = canvasElement;
    //gl = canvas.getContext('webgl');
    gl = canvas.getContext('webgl') || videoElement.getContext('experimental-webgl');
    if (!gl) {
        console.error('WebGL not supported in Worker');
        return false;
    }
    
    // 顶点着色器
    const vsSource = `
        attribute vec2 aPosition;
        varying vec2 vTexCoord;
        
        void main() {
            gl_Position = vec4(aPosition, 0.0, 1.0);
            vTexCoord = aPosition * 0.5 + 0.5;
        }
    `;
    
    // 片段着色器
    const fsSource = `
        precision mediump float;
        varying vec2 vTexCoord;
        uniform sampler2D uSampler;
        
        void main() {
            gl_FragColor = texture2D(uSampler, vTexCoord);
        }
    `;
    
    // 创建着色器程序
    const vertexShader = createShader(gl, gl.VERTEX_SHADER, vsSource);
    const fragmentShader = createShader(gl, gl.FRAGMENT_SHADER, fsSource);
    
    shaderProgram = createProgram(gl, vertexShader, fragmentShader);
    gl.useProgram(shaderProgram);
    
    // 设置顶点缓冲区
    const vertices = new Float32Array([
        -1.0, -1.0,
        1.0, -1.0,
        -1.0, 1.0,
        1.0, 1.0
    ]);
    
    const vertexBuffer = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, vertexBuffer);
    gl.bufferData(gl.ARRAY_BUFFER, vertices, gl.STATIC_DRAW);
    
    const aPosition = gl.getAttribLocation(shaderProgram, 'aPosition');
    gl.enableVertexAttribArray(aPosition);
    gl.vertexAttribPointer(aPosition, 2, gl.FLOAT, false, 0, 0);
    
    // 创建纹理
    texture = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, texture);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    
    // 设置视口
    gl.viewport(0, 0, width, height);
    
    return true;
}

// 创建着色器
function createShader(gl, type, source) {
    const shader = gl.createShader(type);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    
    if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
        console.error('An error occurred compiling the shaders: ' + gl.getShaderInfoLog(shader));
        gl.deleteShader(shader);
        return null;
    }
    
    return shader;
}

// 创建程序
function createProgram(gl, vertexShader, fragmentShader) {
    const program = gl.createProgram();
    gl.attachShader(program, vertexShader);
    gl.attachShader(program, fragmentShader);
    gl.linkProgram(program);
    
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
        console.error('Unable to initialize the shader program: ' + gl.getProgramInfoLog(program));
        return null;
    }
    
    return program;
}

// 处理视频帧
function processFrame(frameData) {
    if (!gl) return;
    
    // 将接收到的ArrayBuffer转换为Blob，然后创建ImageBitmap
    const blob = new Blob([frameData], { type: 'image/webp' });
    
    createImageBitmap(blob).then(bitmap => {
        // 更新纹理
        gl.bindTexture(gl.TEXTURE_2D, texture);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, bitmap);
        
        // 渲染
        gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
        
        // 释放资源
        bitmap.close();
    }).catch(error => {
        console.error('Error processing frame:', error);
    });
}

// 调整画布大小
function resizeCanvas(width, height) {
    if (gl) {
        gl.viewport(0, 0, width, height);
    }
}

// 监听主线程消息
self.onmessage = function(e) {
    const data = e.data;
    
    switch (data.type) {
        case 'init':
            if (initWebGL(data.canvas, data.width, data.height)) {
                self.postMessage({ type: 'init_success' });
            } else {
                self.postMessage({ type: 'init_failed' });
            }
            break;
            
        case 'frame':
            processFrame(data.frame);
            break;
            
        case 'resize':
            resizeCanvas(data.width, data.height);
            break;
            
        case 'close':
            // 清理资源
            if (gl) {
                gl.getExtension('WEBGL_lose_context')?.loseContext();
            }
            self.close(); // 关闭Worker
            break;
    }
};