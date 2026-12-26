// No observers. Factories decorate controls once and dynamic labels keep their icons.
// The path-only definitions are local. No font, framework or icon service is needed.
const paths={
  plus:"M5 12h14M12 5v14",
  minus:"M5 12h14",
  close:"M6 6l12 12M18 6 6 18",
  check:"m4 12 5 5L20 6",
  adopt:"M21 11v1a9 9 0 1 1-6.4-8.6M8.5 11.5l3 3L21 5",
  clear:"M4 8h16M8 8V5h8v3M6 8l1 12h10l1-12m-8 4v4m4-4v4",
  trash:"M3 6h18m-12 0V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7",
  stop:"M6 5h12q1 0 1 1v12q0 1-1 1H6q-1 0-1-1V6q0-1 1-1Z",
  play:"M7 4.6a.8.8 0 0 1 1.2-.7l11.4 7.4a.85.85 0 0 1 0 1.4L8.2 20.1a.8.8 0 0 1-1.2-.7Z",
  pause:"M7 5h2v14H7zM15 5h2v14h-2z",
  left:"m15 5-7 7 7 7",
  right:"m9 5 7 7-7 7",
  back:"M20 12H4m7 7-7-7 7-7",
  next:"M4 12h16m-7 7 7-7-7-7",
  up:"m5 15 7-7 7 7",
  down:"m5 9 7 7 7-7",
  prevClip:"M5 5v14m14-13L9 12l10 6Z",
  nextClip:"M19 5v14M5 6l10 6-10 6Z",
  more:"M5.5 12a1 1 0 1 1-2 0 1 1 0 1 1 2 0M13 12a1 1 0 1 1-2 0 1 1 0 1 1 2 0M20.5 12a1 1 0 1 1-2 0 1 1 0 1 1 2 0",
  fit:"M4 9V5a1 1 0 0 1 1-1h4m6 0h4a1 1 0 0 1 1 1v4m0 6v4a1 1 0 0 1-1 1h-4m-6 0H5a1 1 0 0 1-1-1v-4",
  center:"M4 5h16v14H4zM12 2v5m0 10v5M2 12h5m10 0h5M11 12h2",
  grid:"M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z",
  list:"M9 5h12M9 12h12M9 19h12M3 5h1M3 12h1M3 19h1",
  archive:"M4 9v10q0 1 1 1h14q1 0 1-1V9M3 4h18v5H3zm6 9h6",
  folder:"M3 6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2ZM3 10h18",
  open:"M3 18V6c0-1 1-2 2-2h5l2 3h6a2 2 0 0 1 2 2M3 19l3-8h16l-3 8H3Z",
  upload:"M12 16V3m-5 5 5-5 5 5M4 14v4q0 2 2 2h12q2 0 2-2v-4",
  download:"M12 3v13m-5-5 5 5 5-5M4 15v3q0 2 2 2h12q2 0 2-2v-3",
  publish:"M12 16V3m-5 5 5-5 5 5M8 10H5q-1 0-1 1v8q0 2 2 2h12q2 0 2-2v-8q0-1-1-1h-3",
  image:"M5 4h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V6q0-2 2-2ZM3 16l5-5 6 6m-2-2 4-4 5 5M17.5 8.5a1.5 1.5 0 1 1-3 0 1.5 1.5 0 1 1 3 0",
  film:"M3 5h18v14H3zM7 5v14M17 5v14M3 10h4m-4 4h4m10-4h4m-4 4h4",
  clip:"M5 4h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V6q0-2 2-2Zm5 4 6 4-6 4z",
  choose:"M21 10V6a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h6M10 8l5 4-5 4zm4 10 2.5 2.5L22 15",
  sound:"M3 10v4m4-8v12m5-15v18m5-14v10m4-7v4",
  frame:"M8 4H4v4m0 8v4h4m8 0h4v-4m0-8V4h-4M8 12a4 4 0 1 1 8 0 4 4 0 1 1-8 0",
  book:"M12 6Q7 3 3 5v14q4-2 9 1 5-3 9-1V5q-4-2-9 1Zm0 0v14",
  script:"M6 3h9l4 4v12q0 2-2 2H6q-2 0-2-2V5q0-2 2-2ZM14 3v5h5M8 12h7m-7 4h5",
  slate:"M4.6 10h16v9a2 2 0 0 1-2 2H6.5a2 2 0 0 1-2-2ZM4.6 10 3 6l16-4 1 4ZM8 5l3 3m2-4 3 3",
  board:"M3 5h18v14H3zM9 5v14m6-14v14M3 9h18",
  edit:"m4 16-1 5 5-1L20 8q1-1 0-2l-2-2q-1-1-2 0ZM13.5 6.5l4 4",
  message:"M8 18 4 21V6q0-2 2-2h12q2 0 2 2v10q0 2-2 2ZM8 9h8m-8 4h5",
  comments:"M7 15l-4 3V5q0-2 2-2h11q2 0 2 2v8q0 2-2 2ZM8 18v1h9l4 3V9M7 7h7m-7 4h4",
  review:"M8 18 3 21V6q0-2 2-2h14q2 0 2 2v10q0 2-2 2ZM8 11l2.5 2.5L16 8",
  send:"M3 10.5 21 3l-6 18-4-7-8-3.5ZM11 14 21 3",
  save:"M5 3h11l5 5v11q0 2-2 2H5q-2 0-2-2V5q0-2 2-2ZM8 3v6h7V3M8 21v-7h8v7",
  copy:"M10 8h9q2 0 2 2v9q0 2-2 2h-9q-2 0-2-2v-9q0-2 2-2ZM5 16a2 2 0 0 1-2-2V5q0-2 2-2h9q2 0 2 2",
  paste:"M8 5H6q-2 0-2 2v12q0 2 2 2h12q2 0 2-2V7q0-2-2-2h-2M9 3h6v4H9zm-1 9h8m-8 4h6",
  spark:"M10 4c0 6-2 8-8 8 6 0 8 2 8 8 0-6 2-8 8-8-6 0-8-2-8-8ZM19 2v6m-3-3h6M19 16v5m-2.5-2.5h5",
  auto:"m4 20 11-11 1 1 1 1L6 22Zm8-8 2 2M6 3v6M3 6h6M18 2v4m-2-2h4m-2 12v5m-2.5-2.5h5",
  layers:"m12 3 10 5-10 5L2 8zM2 12l10 5 10-5M2 16l10 5 10-5",
  versions:"M6 6v11q0 2 2 2h7M6 13h5q6 0 6-6M8.5 5a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0M20 5a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0M20 19a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0",
  person:"M5 21v-2a6 6 0 0 1 6-6h2a6 6 0 0 1 6 6v2M16 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0",
  box:"M12 2 3 7v10l9 5 9-5V7ZM3 7l9 5 9-5M12 12v10M7.5 4.5l9 5",
  search:"M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0Zm-2 5 6 6",
  sync:"M4 8a9 9 0 0 1 15-2l2 2m0-5v5h-5M20 16a9 9 0 0 1-15 2l-2-2m0 5v-5h5",
  reset:"M3 11a9 9 0 1 1 2 7M3 5v6h6m3-4v5l3 2",
  palette:"M13 3a9 9 0 0 0-1 18c4 0-1-5 3-6h2c6 0 6-11-4-12ZM7 12h.3M10 8h.3m4 0h.3M17 11h.3",
  split:"M12 3v18M9 6H4v12h5M15 6h5v12h-5",
  speed:"M4 18a10 10 0 1 1 16 0H4Zm8-4 5-5M7 11l1 1m4-5v2",
  tune:"M3 7h4m4 0h10M3 17h10m4 0h4M7 5h4v4H7zm6 10h4v4h-4z",
  lock:"M6 11h12q2 0 2 2v6q0 2-2 2H6q-2 0-2-2v-6q0-2 2-2ZM8 10V7a4 4 0 0 1 8 0v3m-4 5v2",
  link:"M9 15l6-6M7 11l-2 2a4.25 4.25 0 0 0 6 6l2-2M17 13l2-2a4.25 4.25 0 0 0-6-6l-2 2",
  unlink:"M9 15l6-6M7 11l-2 2a4.25 4.25 0 0 0 6 6l2-2M17 13l2-2a4.25 4.25 0 0 0-6-6l-2 2M4 4l3 3m10 10 3 3",
  see:"M2 12Q12-3 22 12 12 27 2 12Zm13 0a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
  hide:"m3 3 18 18M9 6q7-2 13 6l-2 3m-3 2q-8 5-15-5l3-4m4 2a3.5 3.5 0 0 0 5 5",
  select:"M20 10v8q0 2-2 2H6q-2 0-2-2V6q0-2 2-2h9M8 11l4 4 9-10",
  blank:"M4 9V5a1 1 0 0 1 1-1h4m6 0h4a1 1 0 0 1 1 1v4m0 6v4a1 1 0 0 1-1 1h-4m-6 0H5a1 1 0 0 1-1-1v-4M9 12h6",
  clock:"M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 6v6l4 2",
  compare:"M9 4H4q-1 0-1 1v14q0 1 1 1h5V4Zm6 0h5q1 0 1 1v14q0 1-1 1h-5V4Zm-3-2v20",
  cut:"M8.5 6A2.75 2.75 0 1 1 3 6a2.75 2.75 0 1 1 5.5 0Zm0 12A2.75 2.75 0 1 1 3 18a2.75 2.75 0 1 1 5.5 0ZM8 8l13 12M8 16 21 4",
  merge:"M3 6h4a4 4 0 0 1 4 4v4a4 4 0 0 1-4 4H3m8-6h10m-4-4 4 4-4 4",
  target:"M20 12a8 8 0 1 1-16 0 8 8 0 1 1 16 0ZM12 2v4m0 12v4M2 12h4m12 0h4m-11 0h2",
  key:"M12 3l9 9-9 9-9-9Z",
  audio:"M4 9v6h4l5 4V5L8 9Zm13 0q3 3 0 6m2-9q6 6 0 12",
  collapse:"m6 3 6 6 6-6M6 21l6-6 6 6",
  expand:"m6 9 6-6 6 6M6 15l6 6 6-6",
  magic:"M5 4h4M5 8h6M5 12h3M4 3H3v16q0 2 2 2h11M14 5h5v4M16 10q0 5 5 5-5 0-5 5 0-5-5-5 5 0 5-5Z",
  cards:"M8 8h12v12H8ZM4 16V4h12M11.5 12h5M11.5 16h3",
  at:"M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM16 8v6a2.5 2.5 0 0 0 5 0v-2a9 9 0 1 0-4 7.5"
};
const sheet=document.createElement("style");
sheet.textContent=Object.entries(paths).map(([name,path])=>{
  const svg=`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="black" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="${path}"/></svg>`;
  return `[data-icon="${name}"]{--glyph:url("data:image/svg+xml,${encodeURIComponent(svg)}")}`;
}).join("\n");
document.head.append(sheet);

export function icon(control,name,compact=false){
  if(!control||!Object.hasOwn(paths,name))return control;
  control.dataset.icon=name;
  if(compact){
    control.dataset.iconOnly="";
    if(!control.title)control.title=control.getAttribute("aria-label")||control.textContent;
    if(!control.hasAttribute("aria-label"))control.setAttribute("aria-label",control.title);
  }
  return control;
}

// Shared action names, never filenames or user-entered titles.
const verbs={
  close:"关闭|取消|收起名单|✕|×",
  trash:"删除|移除|删除物体|删除空文件夹|取消导出|取消烘焙|移除此行|删除效果|丢弃这行草稿|删键|确认删除",
  check:"确定|确认加入本轮",
  adopt:"标为已解决|确认关联|使用完整素材|用这段|用这张|仍用这张|当前采用|用新稿|采用|只用此镜|使用中",
  select:"全选本类|仅选缺图|全选|按名单勾选|点选",
  clear:"清空|清空已选|取消本类",
  sync:"同步到剪辑|同步取用范围|重新检测|刷新检测|刷新列表|更新|重新读取|重新检查|刷新|刷新意见|同步画面|同步到同场景|换图|替换片段",
  reset:"重新打开|重置通道|重置参数|重置声音|重置|还原默认|恢复建议值|还原已保存|重置视角|恢复默认位置",
  script:"脚本创作|执行脚本|看执行脚本|打开原稿|打开这一稿",
  book:"小说式脚本|创意脚本",
  film:"写广告片|广告片创作",
  magic:"即梦 AI 脚本|按脚本建卡|整理四类卡|重新写",
  slate:"分镜|分镜画布|写短剧|短剧创作|镜头清单",
  spark:"生成|确认生成|发给 Agent 生图|生成新版本|开始渲染|神经渲染|DLSS|生图",
  plus:"新建镜头|新建|添加|添加 API|创建|创建并打开|追加到片尾|添加一行|新建组|＋|+",
  minus:"−",
  archive:"归档|打包工程|打包全量工程",
  folder:"选择文件|从电脑添加|从项目选|查看卡片|导入文件夹",
  list:"全选当前列表|全部|进度|仅建任务|镜头轴",
  grid:"总览|透明网格|预设库|选集|选择模型",
  frame:"合成帧|精校当前帧|镜头卡",
  board:"看分镜|看这镜|放入分镜|排入剪辑",
  image:"作为参考|给镜头配图|图片|场景卡",
  person:"角色卡",
  box:"道具卡|行星轨道|产品展台|金属扭结|空场景",
  sound:"声音|音色参考|音频",
  clip:"放回对应镜头|成片|参考原片|回看原片|看即梦原片|从原片选|回看|回看这镜|原片|即梦|视频|动作示意",
  choose:"只加为候选|用这版|留作备选|取消备选|即梦选片|去即梦选片|选片|保留项",
  see:"预览|未使用|核对来源|环境检查|测试连接",
  hide:"停用|已停用",
  play:"播放|连播|后台启动|▶",
  pause:"暂停",
  stop:"停止排队|停止",
  left:"‹",
  right:"›",
  prevClip:"上一镜",
  nextClip:"下一镜|下一处",
  target:"定位当前|居中|画布居中|用当前位置|在画布定位",
  fit:"适应",
  save:"保存|保存配方|保存场景|保存分镜|保留我的修改",
  versions:"版本|另存为新版本|另存版本|另存并打开|打开所在分支|打开原版本",
  back:"返回|资源库",
  edit:"编辑|编辑文字|开始写",
  message:"添加意见|提意见|意见|写修改意见…|对这镜提意见",
  comments:"沟通|修改意见|回看意见",
  review:"审阅",
  send:"发送|发送给 Agent|发给 Agent",
  upload:"拖入素材或点击导入|导入执行表|导入|导入 .cube|导入素材|导入 GLB|批量导入参考图|读入草稿|选择图片|选择音频",
  publish:"导出|开始导出|导出成片|烘焙并入轨",
  download:"收取到本镜",
  copy:"复制|复制原文|复制调色|复制提示词|复制任务|复制给 Agent|复制清单",
  paste:"粘贴名单|粘贴微信|粘贴调色",
  palette:"调色|分区调色|仅看调色|LUT|LUT 预设库",
  compare:"对比另一版|取消对比|划像|分屏|对比|取消对照|按住对比",
  tune:"微调|精修|皮肤遮罩|启用本镜精修|关闭精修",
  key:"添加关键帧",
  cut:"分割|在此切分",
  merge:"合并前镜",
  link:"关联并分镜|关联镜头",
  speed:"常规变速|曲线变速|应用变速|变速",
  auto:"提示词与任务|自动识别|提示词",
  layers:"全部图层|剧集素材",
  collapse:"收起|收起全部",
  expand:"查看更多",
  more:"•••|···",
  search:"搜索",
  at:"@",
  lock:"锁剪配方与参考片",
  open:"在制|恢复",
  cards:"短剧|素材",
  clock:"待生成"
};
const names=new Map(Object.entries(verbs).flatMap(([key,labels])=>labels.split("|").map(label=>[label,key])));
export function action(control,caption=control.textContent){
  if(typeof caption!=="string"||!caption||control.matches(".d-filename,.name,.cw-option,.d-tile,.cw-preview,.cw-output,.ref-chip,.ref-option,.d-file-title,.d-prompt-photo,.prod-thumb"))return control;
  const text=caption.trim().replace(/^[＋‹▶]\s+/,"");
  const compact=/^(×|✕|＋|\+|−|▶|‹|›|•••|···|@|关闭)$/.test(text);
  let name=names.get(text);
  if(!name){
    if(/^(生成|确认生成|确认使用即梦|请 Agent)/.test(text))name="spark";
    else if(/^保存/.test(text))name="save";
    else if(/^只整理/.test(text))name="magic";
    else if(/^选择/.test(text))name="select";
    else if(/^复制/.test(text))name="copy";
    else if(/^添加|^新建/.test(text))name="plus";
    else if(/^镜头卡 · /.test(text))name="frame";
    else if(/^已移除 /.test(text))name="trash";
    else if(/^分镜\b|^分镜 /.test(text))name="slate";
    else if(/^提意见/.test(text))name="message";
    else if(/^(用在 |使用|✓ 已采用|已采用|选用|采用|同步到)/.test(text))name="adopt";
  }
  return icon(control,name,compact);
}
