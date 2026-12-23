using System;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;
using System.Diagnostics;
using System.Reflection;
using System.Globalization;
using System.Windows.Forms;
using System.Web.Script.Serialization;
using Microsoft.Win32;
using System.Collections.Generic;

class Handoff {
    static readonly JavaScriptSerializer Json = new JavaScriptSerializer { MaxJsonLength = 16777216 };
    static readonly Encoding Utf = new UTF8Encoding(false,true);
    static readonly string Title = LoadTitle();
    static string LoadTitle() {
        using(var s=Assembly.GetExecutingAssembly().GetManifestResourceStream("title"))
        using(var reader=new StreamReader(s,Utf)) return reader.ReadToEnd();
    }
    static string P(params string[] a) { return Path.Combine(a); }
    static string Slash(string a) { return a.Replace('\\','/'); }
    static string Esc(string s) { return Json.Serialize(Slash(s)).Trim('"'); }
    static string Read(string p) { return File.ReadAllText(p,Utf); }

    static string FindResources() {
        var roots = new List<string>();
        foreach (var hive in new[]{Registry.CurrentUser,Registry.LocalMachine}) {
            using(var k=hive.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Uninstall\JianyingPro")) {
                if(k==null) continue;
                var icon=(k.GetValue("DisplayIcon","") as string).Split(',')[0].Trim('"');
                if(!Path.IsPathRooted(icon)) continue;
                var root=Path.GetDirectoryName(icon);
                string version=k.GetValue("DisplayVersion","").ToString();
                if(Regex.IsMatch(version,@"^\d+(\.\d+)+$")) roots.Add(P(root,version));
                roots.Add(root);
            }
        }
        roots.Add(P(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),"JianyingPro"));
        roots.Add(P(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"JianyingPro","Apps"));
        foreach(string root in roots.Where(Directory.Exists)) {
            foreach(string v in new[]{root}.Concat(Directory.GetDirectories(root).Where(
                x=>Regex.IsMatch(Path.GetFileName(x),@"^\d+\.\d+\.\d+\.\d+$")).OrderByDescending(x=>new Version(Path.GetFileName(x))))) {
                string res=P(v,"Resources");
                if(File.Exists(P(v,"JianyingPro.exe")) && Directory.Exists(P(res,"DefaultAdjustBundle")) &&
                    File.Exists(P(res,"lut","config.json")) && File.Exists(P(res,"lut","algorithmConfig.json"))) return res;
            }
        }
        throw new Exception("未找到账户使用的剪映专业版调色资源，请检查是否安装 Windows 版剪映专业版 12。");
    }
    static string DraftRoot(string user) {
        string root=P(user,"Projects","com.lveditor.draft");
        string setting=P(user,"Config","globalSetting");
        if(!File.Exists(setting)) throw new Exception("请先打开一次剪映专业版，退出后再解压。");
        foreach(var line in File.ReadAllLines(setting,Utf)) {
            if(!line.StartsWith("currentCustomDraftPath=")) continue;
            string path=Regex.Replace(line.Substring(line.IndexOf('=')+1).Trim().Trim('"'),@"\\x([0-9a-fA-F]{1,4})",
                m=>((char)Convert.ToInt32(m.Groups[1].Value,16)).ToString()).Replace(@"\\",@"\");
            if(path.Length>0) root=path;
        }
        if(!Path.IsPathRooted(root)||!Directory.Exists(root)) throw new Exception("请检查剪映草稿目录是否可用。\n"+root);
        return Path.GetFullPath(root);
    }
    static void CheckClosed() {
        if(Process.GetProcessesByName("JianyingPro").Length>0)
            throw new Exception("请保存工作并完全退出剪映，再双击本文件。");
    }
    static void Install(string user,string res,Action beforeCommit) {
        string root=DraftRoot(user), dest=P(root,Title), lib=P(user,"Resources","Lut");
        if(Directory.Exists(dest)) throw new Exception("草稿目录已存在，未覆盖。请直接在剪映中查看「"+Title+"」。");
        string id=Guid.NewGuid().ToString().ToUpperInvariant();
        string cfg=P(lib,"LutImportCfg.json"), tmp=cfg+"."+id+".tmp", backup=cfg+"."+id+".bak";
        bool exists=File.Exists(cfg);
        string raw=exists?Read(cfg).Trim():"[]";
        if(!raw.StartsWith("[")||!raw.EndsWith("]")) throw new Exception("LUT 登记表格式不兼容，未修改。");
        var entries=Json.Deserialize<object[]>(raw);
        string stage=P(root,".ws-"+id);
        var created=new List<string>();
        bool changed=false,done=false;
        Directory.CreateDirectory(stage);
        try {
            using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("payload"))
            using(var zip=new ZipArchive(stream,ZipArchiveMode.Read)) {
                foreach(var part in zip.Entries) {
                    var file=Path.GetFullPath(P(stage,part.FullName));
                    if(!file.StartsWith(stage+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase)) throw new InvalidDataException();
                    Directory.CreateDirectory(Path.GetDirectoryName(file));
                    using(var input=part.Open()) using(var output=File.Open(file,FileMode.CreateNew)) input.CopyTo(output);
                }
            }
            string draft=P(stage,"draft_content.json"), meta=P(stage,"draft_meta_info.json");
            string bundle=P(res,"DefaultAdjustBundle");
            string body=Read(draft).Replace("@ID@",id).Replace("@TITLE@",Title).Replace("@BUNDLE@",Esc(bundle));
            string header=Read(meta).Replace("@ID@",id).Replace("@TITLE@",Title).Replace("@ROOT@",Esc(root)).Replace("@FOLDER@",Esc(dest))
                .Replace("@NOW@",((DateTime.UtcNow.Ticks-621355968000000000L)/10).ToString(CultureInfo.InvariantCulture));
            var added=new List<string>();
            Directory.CreateDirectory(lib);
            int count=Directory.GetFiles(P(stage,"Resources","LUT"),"*.cube").Length;
            for(int i=0;i<count;i++) {
                var key="look-"+i;
                var src=P(stage,"Resources","LUT",key+".cube");
                string stem="WS-"+id.Substring(0,8)+"-"+i;
                string dir=P(lib,stem), name=stem+".cube", cube=P(dir,name), image=P(dir,stem+".jpeg");
                if(Directory.Exists(dir)) throw new IOException("已有同名 LUT，未覆盖。");
                Directory.CreateDirectory(dir);
                created.Add(dir);
                File.Copy(src,cube);
                File.Copy(Path.ChangeExtension(src,"jpeg"),image);
                foreach(var k in new[]{"config.json","algorithmConfig.json"}) File.Copy(P(res,"lut",k),P(dir,k));
                added.Add(Json.Serialize(new{title=name,path=Slash(cube),imagePath=Slash(image),
                    originPath=Slash(P(dest,"Resources","LUT",key+".cube"))}));
                body=body.Replace("@NAME"+i+"@",Esc(name)).Replace("@PATH"+i+"@",Esc(cube+";"+bundle));
            }
            Json.DeserializeObject(body);
            Json.DeserializeObject(header);
            File.WriteAllText(draft,body,Utf);
            File.WriteAllText(meta,header,Utf);
            string merged=raw.Substring(0,raw.Length-1)+(entries.Length==0?"":",")+"\n"+string.Join(",\n",added)+"\n]";
            if(Json.Deserialize<object[]>(merged).Length!=entries.Length+count) throw new InvalidDataException();
            using(var writer=new StreamWriter(File.Open(tmp,FileMode.CreateNew),Utf)) writer.Write(merged);
            beforeCommit();
            if(exists) {
                if(Read(cfg).Trim()!=raw) throw new IOException("剪映正在更新 LUT 库，请稍后重试。");
                File.Replace(tmp,cfg,backup);
            } else File.Move(tmp,cfg);
            changed=true;
            Directory.Move(stage,dest);
            done=true;
        } finally {
            if(!done) {
                if(changed) {
                    if(exists) File.Replace(backup,cfg,null);
                    else File.Delete(cfg);
                }
                if(File.Exists(tmp)) File.Delete(tmp);
                foreach(string path in created) Directory.Delete(path,true);
                if(Directory.Exists(stage)) Directory.Delete(stage,true);
            }
        }
    }
    [STAThread] static int Main() {
        try {
            CheckClosed();
            Install(P(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"JianyingPro","User Data"),FindResources(),CheckClosed);
            MessageBox.Show("已解压并绑定 LUT。\n打开剪映中的「"+Title+"」，重新链接原片即可。","解压完成");
            return 0;
        } catch(Exception e) {
            MessageBox.Show(e.Message,"未解压新草稿",MessageBoxButtons.OK,MessageBoxIcon.Warning);
            return 1;
        }
    }
}
