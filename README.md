# tela 出片台 (tela Studio)

一个给 **MiniMax-H3** 视频模型用的本地出片工作台。多卡并行、实时进度、成片对比、质检归档，跑在 Windows 桌面上，不依赖浏览器。

![screenshot](docs/screenshot.png)

> 截图只是界面示意，实际界面按你的显卡和金标不同。

---

## 它解决什么问题

用 `tela` 这个 C++/CUDA 引擎跑 H3 视频，命令行参数多、多卡要开多个实例、成片散落各处。这个工作台把下面这些做成一个窗口：

- **多卡看板** — 四张卡各一个引擎实例，一页看全部状态、进度、队列
- **中文稿编辑** — 中文提示词可以直接改，英文正文由人确认后提交（避免两份稿子走偏）
- **参考图预览** — 按行顺序对应 `<Picture 1..N>`，缩略图带编号
- **实时进度** — 百分比、已用/预计、逐条队列
- **并排对比** — 勾选 2–4 条成片，同帧同步播放
- **质检闸门** — 8bit / 音轨 / 时长 / 抽帧，不合格标红
- **定版与废片** — 标记并写进项目状态文件，附理由
- **提交前预检** — 参考图数量对不上 `<Picture N>`、帧数不是 `17n+5`、镜头号选错，一律拦下
- **自动归档** — 按 `EP/镜号` 落到 `视频\<EP>\<镜号>\`

---

## 系统要求

| 项 | 要求 |
|---|---|
| 操作系统 | Windows 10 / 11（64 位） |
| 显卡 | **NVIDIA**，单卡显存 **≥ 22 GB**（RTX 3090 / 4090 实测可用） |
| 驱动 | CUDA 12.x 兼容驱动 |
| 运行时 | **WebView2 Runtime**（Win11 自带；Win10 可能需安装） |
| 磁盘 | 程序 40 MB；模型约 **60 GB**；成片按需 |
| 内存 | 建议 64 GB 以上 |

> ⚠️ **不支持 AMD / Intel 显卡，不支持 macOS / Linux 桌面。**

---

## 需要自己下载的东西（重点）

程序本体**不含**引擎和模型，体积太大。你需要准备四样：

### 1. tela 引擎

**下载地址**：<https://github.com/sfumato-ai/tela/releases>

到 Releases 页找 **Windows x86_64** 的 zip（约 600 MB），例如 `tela-windows-x86_64.zip`。

解压到任意目录，例如：

```
C:\tela\
├── bin\
│   ├── tela.exe
│   └── cublasLt64_12.dll      ← 约 640 MB，必须有
├── presets\
└── models\
```

> 项目主页：<https://github.com/sfumato-ai/tela>
> 完整 CLI 文档：见该仓库 README

### 2. 模型文件（约 60 GB）

**下载源**：

- HuggingFace：<https://huggingface.co/Comfy-Org/MiniMax-H3>
- HuggingFace（INT4 量化版，更省显存）：<https://huggingface.co/sfumato-ai/MiniMax-H3-INT4>
- 国内镜像（ModelScope）：<https://modelscope.cn/models/Comfy-Org/MiniMax-H3>

**最省事的下载方式**（需要先 `pip install huggingface_hub`）：

```bash
# 视频 VAE + 音频 VAE
huggingface-cli download Comfy-Org/MiniMax-H3 \
  vae/minimax_h3_video_vae_int8_convrot.safetensors \
  vae/minimax_h3_audio_vae_fp32.safetensors \
  --local-dir D:/AI/ComfyUI/models

# 文本编码器（INT8 版，25.9 GB）
huggingface-cli download Comfy-Org/MiniMax-H3 \
  text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors \
  --local-dir D:/AI/ComfyUI/models

# 主检查点（ref2va，19.5 GB）
huggingface-cli download Comfy-Org/MiniMax-H3 \
  diffusion_models/minimax_h3_ref2va_pruned_int8_convrot.safetensors \
  --local-dir D:/AI/ComfyUI/models
```

**必须的文件清单**：

| 文件 | 大小 | 放在 | 用途 |
|---|---|---|---|
| `minimax_h3_ref2va_pruned_int8_convrot.safetensors` | 19.5 GB | `diffusion_models\` | **主检查点**（参考图模式） |
| `minimax_h3_fl2va_pruned_int8_convrot.safetensors` | 19.5 GB | `diffusion_models\` | 可选（首尾帧模式） |
| `qwen3vl_32b_minimax_h3_int8_convrot.safetensors` | 25.3 GB | `text_encoders\` | **文本编码器** |
| `minimax_h3_video_vae_int8_convrot.safetensors` | 2.6 GB | `vae\` | **视频 VAE** |
| `minimax_h3_audio_vae_fp32.safetensors` | 577 MB | `vae\` | **音频 VAE** |
| `pika_h3_flex_ref2va_v1_bf16.safetensors` | 1.8 GB | `loras\` | 6 步加速 LoRA |
| `h3-realism-people-t2v-i2v-r2v.safetensors` | 125 MB | `loras\` | 写实人物 LoRA |
| `camera_motion_h3_lora_v1_1000_pruned.safetensors` | 148 MB | `loras\` | 运镜 LoRA |

> **只要跑起来**：前五行（检查点 + 文本编码器 + 两个 VAE）就够了，约 **67 GB**。
> 三个 LoRA 是可选的画质/风格增强。

### 3. ffmpeg

**下载地址**：<https://www.gyan.dev/ffmpeg/builds/> （选 `ffmpeg-release-essentials.zip`）

或 <https://github.com/BtbN/FFmpeg-Builds/releases>

解压后确认这个目录下有 `ffmpeg.exe` 和 `ffprobe.exe`，例如：

```
C:\ffmpeg\bin\
├── ffmpeg.exe
└── ffprobe.exe
```

用途：出片后质检、抽帧。

### 4. WebView2 Runtime

**下载地址**：<https://developer.microsoft.com/microsoft-edge/webview2/>

选 **Evergreen Standalone Installer**（x64）。Win11 一般自带，跳过即可。

---

## 安装

### 方式 A：用打包好的 exe（推荐）

1. 到 [Releases](../../releases) 下载 `telaStudio_v1.zip`（约 16 MB）
2. 解压到任意目录，例如 `D:\tela-studio\`
3. 双击 `telaStudio.exe`
4. **首次启动会弹出路径设置窗口**，逐项填写你机器上的真实路径：

   | 项 | 填什么 |
   |---|---|
   | tela 引擎 | `C:\tela\bin\tela.exe` |
   | tela 模型目录 | 放 `.safetensors` 的 models 目录 |
   | ffmpeg 目录 | `ffmpeg.exe` 所在目录 |
   | 项目根目录 | 任意目录（提示词和成片会放这里） |
   | 输出 / 日志 / ComfyUI 模型目录 | 会自动创建，可留空或同上 |

5. 点「保存并重启」→ 设置窗口消失，进入主界面

### 方式 B：从源码跑

```bash
git clone https://github.com/RuiruiTTKX/tela-studio.git
cd tela-studio

pip install pywebview

# 把 config.example.json 复制成 src/config.json 并改成你的路径
copy config.example.json src\config.json

python src\app.py
```

---

## 使用

### 第一步：启动引擎

左上角四张显卡卡片。**GPU 编号从 0 开始**，默认启用 GPU1 和 GPU3（可按你的机器改 `src/config.json` 里的 `devices`）。

点卡片上的 **「启动」**，等 **60–90 秒**（要加载 21 GB 模型进显存）。状态变绿「就绪」才能提交。

> 同一张卡只能跑一条任务（21 GB 显存占满）。多卡才能真并行。

### 第二步：选提示词

中间「提交」区：

1. 选 **剧集**（扫 `<项目根>\短剧项目\剧集\EPxxx\制作成果\prompts_epxxx\*.txt`）
2. 选 **提示词文件**
3. 下面的**中文框可以直接改**（这是给你看的稿子，不发给模型）

> 提交给模型的是同名 `.txt` 里的**英文正文**。程序会自动剥掉 `SKILLS SCANNED` 行、`Q1_FACTS`~`Q6_TECH` 六问、以及文件尾的中文备注块。

### 第三步：配参考图

参考图按**行顺序**对应提示词里的 `<Picture 1>` `<Picture 2>` ……

每行格式：`完整路径[:尺寸]`，例如：

```
C:\tela\refs\r1_yard.png:0.92mp
C:\tela\refs\r2_face.png:0.92mp
```

> `` 后面是可选的分辨率提示（`0.92mp` 或 `1280x736`）。

### 第四步：提交

- **派给**：自动（选最闲的卡）或指定某张卡
- **种子**：单个数字，或 `1,2,3` 批量提交多条
- 点 **「提交生成」**

提交前程序会自动预检，以下情况**直接拦下**：

- 提示词引用 `<Picture 4>` 但只给了 3 张参考图
- 帧数不满足 `17n+5`（会被 VAE 静默改掉）
- 首帧/尾帧路径不存在

### 第五步：看片与定版

右栏「生成记录」：

- **播** — 预览
- **下** — 下载
- **检** — 跑质检（8bit / 音轨 / 时长 / 抽帧）
- **定** — 标记定版并写理由
- **废** — 标记废片并写原因

勾选 2–4 条，点 **「对比选中」**，可以同帧并排比较，支持逐帧步进（1/24 秒）。

---

## 构建自己的 exe

```powershell
cd tela-studio
pip install pyinstaller pywebview

cd src
python -m PyInstaller --noconfirm --onedir --windowed ^
  --icon tela.ico ^
  --name telaStudio ^
  --add-data "server.py;." ^
  --add-data "index.html;." ^
  --add-data "tela.ico;." ^
  --add-data "config.json;." ^
  --hidden-import server ^
  app.py
```

产物在 `src\dist\telaStudio\`，整个文件夹拷走就能用。

---

## 目录结构

```
tela-studio/
├── src/
│   ├── app.py           桌面主程序（pywebview）
│   ├── server.py        后端（HTTP + 引擎管理 + 质检 + 归档）
│   ├── index.html       界面
│   ├── tela.ico         图标
│   └── config.json      路径配置（首次启动生成，不要提交到 git）
├── build/
│   └── build.ps1        一键打包脚本
├── docs/
│   ├── 安装说明.txt
│   ├── 模型清单.md
│   └── screenshot.png
├── config.example.json
├── README.md
├── LICENSE
└── .gitignore
```

---

## 常见问题

**Q：双击没反应？**
看日志 `<日志目录>\app.log`。

**Q：窗口一片空白？**
后端没起来。检查「路径设置」里 tela 引擎路径对不对。

**Q：引擎一直「异常」？**
看 `<日志目录>\tela_serve.log`。常见原因：`cublasLt64_12.dll` 缺失、显存不够、路径含中文。

**Q：提示「中文已改，英文未重出」？**
你改过中文稿，需要重新生成英文正文才能提交。这是故意的闸门。

**Q：能不能一张卡跑两条？**
不能。一条 8 秒 720p 要占 21 GB 显存。

**Q：支持 Linux 吗？**
不支持。tela 虽然是 C++/CUDA，但本工作台的窗口层用 PyWebView + WinForms，只在 Windows 上跑。

**Q：模型太大，能不能只下必需的？**
可以。见上文「必须的文件清单」，只要前五行约 67 GB 就能跑。

---

## 致谢

- [sfumato-ai/tela](https://github.com/sfumato-ai/tela) — H3 的 C++/CUDA 推理引擎
- [MiniMax](https://huggingface.co/MiniMaxAI/MiniMax-H3) — H3 模型
- [Comfy-Org/MiniMax-H3](https://huggingface.co/Comfy-Org/MiniMax-H3) — 模型打包

## 许可

MIT。见 [LICENSE](LICENSE)。
