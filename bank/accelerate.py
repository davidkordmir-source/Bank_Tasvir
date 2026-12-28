"""Small, optional OpenGL pass for the virtual mosaic. CPU and GLSL share the transfer function.

The display is derived from the posted RGBA mosaic, never from scientific band values.
Qt objects stay on the GUI thread. All shader source is local and constant.
"""
import numpy as np
from PySide6.QtGui import QGuiApplication, QImage, QOffscreenSurface, QOpenGLContext, QSurfaceFormat

from .native_ui import image

VERTEX = """#version 330 core
out vec2 uv;
void main(){
    vec2 p = vec2(gl_VertexID == 1 ? 2.0 : 0.0, gl_VertexID == 2 ? 2.0 : 0.0);
    uv = vec2(p.x, 1.0-p.y);
    gl_Position = vec4(p*2.0-1.0,0.0,1.0);
}"""

FRAGMENT = """#version 330 core
in vec2 uv;
uniform sampler2D source;
uniform vec3 settings;
out vec4 color;
void main(){
    vec4 texel = texture(source,uv);
    vec3 rgb = texel.rgb;
    if(settings.z > 0.0){
        vec2 stepUV = 1.0/vec2(textureSize(source,0));
        vec3 delta = vec3(0);
        const vec2 offsets[4] = vec2[4](vec2(1,0),vec2(-1,0),vec2(0,1),vec2(0,-1));
        for(int i=0;i<4;i++){
            vec4 near = texture(source,uv+offsets[i]*stepUV);
            delta += (rgb-near.rgb)*near.a;
        }
        rgb += delta*settings.z;
    }
    rgb = (rgb-vec3(0.5))*settings.y+vec3(0.5+settings.x);
    color = vec4(clamp(rgb,0.0,1.0)*texel.a,texel.a);
}"""


def transfer(frame, brightness=0, contrast=100, detail=0):
    """Vectorized fallback, with transparent neighbours excluded from sharpening."""
    if brightness == 0 and contrast == 100 and not detail:
        return frame
    frame = frame.convertToFormat(QImage.Format_RGBA8888)
    pixels = np.frombuffer(frame.constBits(), dtype=np.uint8).reshape(frame.height(),frame.width(),4)
    output = pixels.copy()
    rgb = output[:,:,:3].astype(np.float32)
    if detail:
        delta = np.zeros_like(rgb)
        for axis in (0,1):
            # For each edge, send opposite contributions to the two neighbours.
            source, diff = (np.moveaxis(x,axis,0) for x in (rgb,delta))
            alpha = np.moveaxis(pixels[:,:,3:4],axis,0).astype(np.float32)/255
            edge = source[1:]-source[:-1]
            diff[1:] += edge*alpha[:-1]
            diff[:-1] -= edge*alpha[1:]
        rgb += delta*(detail/200)
    rgb -= 127.5
    rgb *= contrast/100
    rgb += 127.5+brightness*2.55
    rgb *= pixels[:,:,3:4].astype(np.float32)/255
    output[:,:,:3] = np.rint(np.clip(rgb,0,255)).astype(np.uint8)
    # Both paths operate on the mosaic's binary coverage alpha.
    return image(output)


class DisplayEngine:
    def __init__(self):
        self.ctx = self.surface = self.shader = self.vao = None
        self.renderer = ""
        self.status = "CPU"
        self.failed = False

    def initialize(self):
        if QGuiApplication.platformName() in ("offscreen","minimal"):
            raise RuntimeError("headless")
        from PySide6.QtOpenGL import QOpenGLShader, QOpenGLShaderProgram, QOpenGLVertexArrayObject
        fmt = QSurfaceFormat()
        fmt.setVersion(3,3)
        fmt.setProfile(QSurfaceFormat.CoreProfile)
        self.ctx = QOpenGLContext()
        self.ctx.setFormat(fmt)
        if not self.ctx.create() or self.ctx.isOpenGLES() or self.ctx.format().version() < (3,3):
            raise RuntimeError("OpenGL 3.3")
        self.surface = QOffscreenSurface()
        self.surface.setFormat(self.ctx.format())
        self.surface.create()
        if not self.surface.isValid() or not self.ctx.makeCurrent(self.surface):
            raise RuntimeError("OpenGL surface")
        self.renderer = self.ctx.functions().glGetString(0x1F01) or ""
        self.shader = QOpenGLShaderProgram()
        if not (self.shader.addShaderFromSourceCode(QOpenGLShader.Vertex,VERTEX)
                and self.shader.addShaderFromSourceCode(QOpenGLShader.Fragment,FRAGMENT)
                and self.shader.link()):
            raise RuntimeError(self.shader.log())
        self.vao = QOpenGLVertexArrayObject()
        if not self.vao.create():
            raise RuntimeError("OpenGL VAO")

    def draw(self,frame,brightness,contrast,detail):
        from PySide6.QtOpenGL import QOpenGLFramebufferObject, QOpenGLTexture
        if not self.shader:
            self.initialize()
        elif not self.ctx.makeCurrent(self.surface):
            raise RuntimeError("OpenGL")
        if not frame or frame.isNull():
            return frame
        target = QOpenGLFramebufferObject(frame.size())
        if not target.isValid() or not target.bind():
            raise RuntimeError("FBO")
        texture = QOpenGLTexture(frame, QOpenGLTexture.DontGenerateMipMaps)
        try:
            if not texture.isCreated() or not texture.isStorageAllocated() or not self.shader.bind():
                raise RuntimeError("OpenGL texture")
            texture.setWrapMode(QOpenGLTexture.ClampToEdge)
            texture.setMinMagFilters(QOpenGLTexture.Nearest,QOpenGLTexture.Nearest)
            texture.bind(0)
            self.shader.setUniformValue(self.shader.uniformLocation("settings"),
                                        brightness/100,contrast/100,detail/200)
            f = self.ctx.functions()
            f.glViewport(0,0,frame.width(),frame.height())
            self.vao.bind()
            f.glDrawArrays(4,0,3)  # GL_TRIANGLES, one viewport-covering triangle.
            result = target.toImage()
            if result.isNull() or f.glGetError():
                raise RuntimeError("GL readback")
            return result
        finally:
            self.vao.release()
            texture.destroy()
            self.shader.release()
            target.release()

    def apply(self,frame,brightness=0,contrast=100,detail=0,*,auto=True):
        self.status = "CPU"
        if auto and not self.failed:
            try:
                result = self.draw(frame,brightness,contrast,detail)
                sw = ("llvmpipe","softpipe","software","swiftshader","gdi generic")
                self.status = "OpenGL · نرم‌افزاری" if any(k in self.renderer.lower() for k in sw) else "OpenGL"
                return result
            except (RuntimeError, ValueError, ImportError, AttributeError, OSError, TypeError):
                self.failed = True
                self.close()
            finally:
                if self.ctx:
                    self.ctx.doneCurrent()
        return transfer(frame,brightness,contrast,detail)

    def close(self):
        if self.ctx and self.surface and self.ctx.makeCurrent(self.surface):
            if self.vao:
                self.vao.destroy()
            self.vao = self.shader = None
            self.ctx.doneCurrent()
        if self.surface:
            self.surface.destroy()
        self.surface = self.ctx = None
