# WsMotion 三维制作

复杂镜头可直接交付视频。日常调整物体、材质和镜头可使用 Studio 里的「三维工作室」。两条路径都以固定帧时间采样，通过 WebGL 读取像素交给 FFmpeg，不依赖录屏、Node.js、npm 或外部 CDN。

## 直接出片

从工作区根目录运行。示例使用程序化金属叶片、环境反射、着色器背景、粒子和绕行摄影机。输出默认 2560×1440、30 fps、6 秒，无音轨。

```powershell
.venv/Scripts/python.exe -m motionforge render-3d scripts/three-ribbon.mjs -o tasks/_cache/ribbon.mp4
.venv/Scripts/python.exe -m motionforge render-3d scripts/three-ribbon.mjs -o tasks/_cache/ribbon.mov
```

- MP4 使用 H.264。MOV 使用 ProRes 4444 和直通 Alpha，示例会隐藏背景以便合成。实际任务中将源码放在任务的 `02-work/`，成片放到 `04-deliver/`，待合成的透明视频放到 `project/assets/`。
- `--width 1440 --height 2560 --duration 8 --fps 30` 可调整画幅和时间。尺寸必须为偶数。单次出帧数量为时长乘以帧率后向上取整。
- 程序自动查找本机 Chrome、Edge 或 Chromium。可用 `--browser` 指定路径。显卡不可用时可试 `--software`。独立命令使用临时浏览器配置与本机回环服务，退出时关闭，不打开 Studio。
- 默认拒绝覆盖。使用 `--replace` 时先写临时视频，检查编码格式、尺寸、帧率、帧数和首帧后才替换。进一步验收可运行 `python -m motionforge verify <视频>`。
- 仅运行可信脚本。用 `--assets <专用素材目录>` 提供本地贴图、GLB 或辅助模块。脚本用 `./assets/` 相对路径访问，保持所有依赖本地化。命令只显式提供脚本本身和指定素材目录，不自动发布整个工作区。

### 脚本接口

默认导出初始化函数，返回逐帧函数。两者都支持异步。入口文件使用 `.mjs` 或 `.js`。完整示例见 [three-ribbon.mjs](scripts/three-ribbon.mjs)。

```js
export default function setup({ THREE: T, renderer, width, height, frames, fps, duration, alpha, assets }) {
  const world = new T.Scene();
  const camera = new T.PerspectiveCamera(40, width / height, 0.1, 100);
  camera.position.z = 5;
  if (!alpha) world.background = new T.Color(0x101820);
  const mesh = new T.Mesh(new T.TorusKnotGeometry(), new T.MeshNormalMaterial());
  world.add(mesh);
  return ({ frame, time, progress }) => {
    mesh.rotation.y = Math.PI * 2 * frame / frames;
    renderer.render(world, camera);
  };
}
```

- `frame` 从 0 开始，`time = frame / fps`，`progress` 从 0 到 1。无缝循环可用 `frame / frames` 避免首尾重复。程序化随机数需要自行固定种子。
- 脚本可自行构建几何、实例化、骨骼、GLSL、自定义离屏通道和后期。普通路径最终画到默认帧缓冲，回调不返回值，宿主自动翻转 Y 并对透明输出解除预乘。自定义管线也可直接返回从左上开始的直通 RGBA8 `Uint8Array`，长度必须是宽×高×4。
- `three` 和 `three/addons/` 解析到仓库内的 Three.js r180。随包提供 GLTFLoader、RoundedBoxGeometry、RoomEnvironment 和 BufferGeometryUtils。可在素材目录提供其他兼容模块。授权见 [MIT 许可证](motionforge/studio/web/vendor/three/LICENSE)。
- 脚本直接渲染不写入现有工程，不自动缓存任意脚本结果。需要二次排版时，把 MOV 作为普通素材导入 Studio。

## Studio 可视化制作

1. 在目标工程点击「三维工作室」。新场景默认从主时间轴当前时间开始。复用场景时可先选中对应的三维视频图层再进入。
2. 选择场景预设、添加几何体或导入 GLB。支持嵌入二进制贴图和缓冲区的 glTF 2.0 GLB，单文件上限 256 MiB。外部 URI、需要 Draco、Meshopt、KTX2 解码的文件请先转换。模型居中归一化，默认保留原材质，可选择内置动作或覆盖材质。
3. 拖动画面环绕，滚轮变焦，双击选中物体。物体轨道支持位置、欧拉旋转和缩放，摄影机轨道支持水平角、俯仰角、距离、视场角与目标点。先点「添加关键帧」，再移动播放头调参即可自动补键。缓动可选平滑、线性、保持。自转和环绕速度叠加在关键帧上。
4. 预览可切换四分之一、二分之一和原尺寸。原尺寸取工程的 renderCanvas。烘焙不受预览档位影响。界面需要支持 WebGL2 和浮点渲染的浏览器。
5. 「保存场景」把源数据写入 `spec.json` 的 `scenes3d`。已入轨图层继续使用上一次烘焙结果。「烘焙并入轨」先保存源数据，再按工程分辨率与帧率生成透明 MOV。等待成功提示后返回 Studio。烘焙期间保持页面打开。
6. 同一场景再次烘焙更新既有视频图层，保留二维变换、蒙版和混合模式。名称与入出点取自三维场景，请在三维面板调整这些值。工程发生并发修改时拒绝覆盖。场景保存和视频入轨都是可撤销编辑。

### 素材和缓存

- GLB 存在 `project/assets/three/models/`，MOV 存在 `project/assets/three/renders/`。按模型内容、渲染代码、场景、时长、尺寸、帧率计算缓存键。名称、入点、二维文字和音乐修改不影响视频内容。切换场景或修改模型的渲染参数后重新烘焙即可。
- 旧 MOV 保留以支持撤销和缓存复用。不再引用的旧版本可能占用磁盘。迁移时保留完整任务目录。
- 导出 AE 使用视频素材和原有二维图层属性。三维网格、材质和镜头的修改仍在源场景或脚本中进行。AEP 最终画面需在实际 AE 环境复查。

## 回归

```powershell
.venv/Scripts/python.exe -m unittest tests.test_three scripts.test_three_studio scripts.test_three_cli
```

测试使用隔离目录，覆盖 GLB、关键帧、重开、缓存、入轨、AE 素材引用、断线、版本冲突、撤销、直通像素和失败时保留旧文件。
