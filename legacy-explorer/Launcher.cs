using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;
using System.Drawing;
using System.Threading.Tasks;
using System.Net;
using System.Linq;
class Launcher : Form {
    TextBox config = new TextBox {ReadOnly=true};
    ComboBox contexts = new ComboBox {DropDownStyle=ComboBoxStyle.DropDownList};
    TextBox info = new TextBox {Multiline=true,ReadOnly=true,ScrollBars=ScrollBars.Vertical};
    Button pick = new Button {Text="选择配置"};
    Button connect = new Button {Text="连接并打开"};
    LinkLabel link = new LinkLabel {AutoSize=true};
    Process service;
    string root=AppDomain.CurrentDomain.BaseDirectory;
    string error="";
    [STAThread] static void Main(){
        Application.EnableVisualStyles();
        Application.Run(new Launcher());
    }
    Launcher(){
        Text="Rancher Lite · 官方 Cluster Explorer 启动器";
        ClientSize=new Size(610,280);
        Font=new Font("Microsoft YaHei UI",10);
        StartPosition=FormStartPosition.CenterScreen;
        FormBorderStyle=FormBorderStyle.FixedDialog;
        MaximizeBox=false;
        Controls.AddRange(new Control[]{config,contexts,info,pick,connect,link});
        config.SetBounds(18,20,442,32);
        pick.SetBounds(470,17,120,34);
        contexts.SetBounds(18,66,442,32);
        connect.SetBounds(470,63,120,34);
        link.SetBounds(18,110,560,28);
        info.SetBounds(18,146,572,112);
        config.Text=Environment.GetEnvironmentVariable("KUBECONFIG")??Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile),".kube","config");
        pick.Click+=async delegate {
            using(var dialog=new OpenFileDialog {Title="选择受信任的 kubeconfig"}){
                if(dialog.ShowDialog()==DialogResult.OK){config.Text=dialog.FileName;await LoadConfig();}
            }
        };
        connect.Click+=async delegate {await StartDashboard();};
        link.LinkClicked+=delegate {OpenPage();};
        FormClosed+=delegate {StopService();};
        Shown+=async delegate {await LoadConfig();};
    }
    void Busy(bool active){
        pick.Enabled=contexts.Enabled=!active;
        connect.Enabled=!active && contexts.SelectedIndex>=0;
    }
    ProcessStartInfo Command(string name,string args){
        var cmd=new ProcessStartInfo(Path.Combine(root,name+".exe"),args);
        cmd.UseShellExecute=false;
        cmd.CreateNoWindow=true;
        cmd.RedirectStandardOutput=cmd.RedirectStandardError=true;
        cmd.StandardOutputEncoding=cmd.StandardErrorEncoding=System.Text.Encoding.UTF8;
        cmd.EnvironmentVariables["KUBECONFIG"]=config.Text;
        return cmd;
    }
    async Task<string> Read(string args){
        using(var p=Process.Start(Command("kubectl",args))){
            var errors=p.StandardError.ReadToEndAsync();
            var output=p.StandardOutput.ReadToEndAsync();
            if(await Task.WhenAny(output,Task.Delay(15000))!=output){
                p.Kill();throw new Exception("连接超时，请检查网络和认证插件。");
            }
            await Task.Run(()=>p.WaitForExit());
            if(p.ExitCode!=0)throw new Exception(await errors);
            return (await output).Trim();
        }
    }
    async Task LoadConfig(){
        Busy(true);contexts.Items.Clear();
        try{
            var names=await Read("config get-contexts -o name");
            foreach(var name in names.Split(new[]{'\r','\n'},StringSplitOptions.RemoveEmptyEntries)) contexts.Items.Add(name);
            if(contexts.Items.Count==0)throw new Exception("请选择包含上下文的 kubeconfig。");
            contexts.SelectedIndex=0;
            try{var current=await Read("config current-context");if(contexts.Items.Contains(current))contexts.SelectedItem=current;}catch{}
            info.Text="确认目标上下文后点击“连接并打开”。关闭启动器会停止本地服务。";
        }catch(Exception e){info.Text=e.Message;}
        finally{Busy(false);}
    }
    void StopService(){
        link.Text="";
        if(service!=null){
            try{if(!service.HasExited)service.Kill();}catch{}
            service.Dispose();service=null;
        }
    }
    void OpenPage(){
        try{Process.Start(new ProcessStartInfo(link.Text){UseShellExecute=true});}
        catch{info.Text="请复制上方地址到浏览器打开。";}
    }
    async Task StartDashboard(){
        Busy(true);
        try{
            string name=contexts.Text;
            if(name.Contains("\"")||name.EndsWith("\\"))throw new Exception("无法识别上下文名称。");
            string context="--context=\""+name+"\"";
            info.Text="正在连接 "+name;
            await Read(context+" --request-timeout=7s get --raw=/version");
            StopService();error="";
            service=new Process{StartInfo=Command("steve",context)};
            service.ErrorDataReceived+=(sender,eventArgs)=>{if(eventArgs.Data!=null) error=eventArgs.Data;};
            service.Start();service.BeginErrorReadLine();
            var output=service.StandardOutput.ReadLineAsync();
            int port;
            if(await Task.WhenAny(output,Task.Delay(25000))!=output || !int.TryParse(await output,out port))
                throw new Exception("Dashboard 启动失败。"+error);
            string url="http://127.0.0.1:"+port+"/";
            var probe=(HttpWebRequest)WebRequest.Create(url);
            probe.Proxy=null;probe.Timeout=5000;
            using(var response=await probe.GetResponseAsync()){}
            link.Text=url;
            info.Text="已启动 "+name+"。如浏览器没有弹出，请点击上方地址。切换连接前请保存编辑。";
            OpenPage();
        }catch(Exception e){info.Text=e.Message;if(link.Text=="")StopService();}
        finally{Busy(false);}
    }
}
