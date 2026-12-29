const fs = require("fs/promises");
const path = require("path");
const { spawn } = require("child_process");
const ROOT = path.resolve(__dirname,"..");
async function build(config, target) {
  await new Promise((resolve,reject)=>{
    const child=spawn(process.execPath,[require.resolve("electron-builder/cli.js"),"--config",config,...target],{cwd:ROOT,stdio:"inherit",windowsHide:true});
    child.on("error",reject);child.on("exit",code=>code===0?resolve():reject(Error("Verification build failed: "+code)));
  });
}
async function main(){
 const version=require("../package.json").version;
 const parts=version.split(".").map(Number);if(parts.length!==3||parts[2]<1)throw Error("Specify a valid patch release");
 const older=[parts[0],parts[1],parts[2]-1].join(".");
 const root=path.join(ROOT,"tmp","update-verification-"+Date.now());
 const fixture={root,appId:"cloud.yunyu.updater.verification."+Date.now(),exeName:"YunyuUpdaterVerification",oldVersion:older,newVersion:version,port:Number(process.env.YUNYU_UPDATE_TEST_PORT||8899)};
 for(const v of [older,version]){
  const appDir=path.join(root,"app-"+v);await fs.mkdir(appDir,{recursive:true});
  await fs.cp(path.join(ROOT,"desktop-app"),path.join(appDir,"desktop-app"),{recursive:true});
  await fs.writeFile(path.join(appDir,"package.json"),JSON.stringify({name:"yunyu-updater-verification",version:v,description:"Isolated update integration verification",author:"Yunyu",main:"desktop-app/main.js"},null,2));
  const config={appId:fixture.appId,productName:"Yunyu Updater Verification",directories:{app:appDir,output:path.join(root,"output-"+v)},electronDist:path.join(ROOT,"node_modules/electron/dist"),electronVersion:require("electron/package.json").version,files:["desktop-app/**","package.json"],win:{icon:path.join(ROOT,"desktop-app/icon.ico"),executableName:fixture.exeName,target:[{target:"nsis",arch:["x64"]}]},nsis:{oneClick:false,perMachine:false,allowToChangeInstallationDirectory:true,createDesktopShortcut:false,createStartMenuShortcut:false,runAfterFinish:false,deleteAppDataOnUninstall:false,artifactName:"UpdaterVerification-Setup-"+v+".exe"}};
  const configPath=path.join(root,"config-"+v+".json");await fs.writeFile(configPath,JSON.stringify(config,null,2));await build(configPath,v===older?["--dir"]:["--win","nsis"]);
 }
 await fs.writeFile(path.join(ROOT,"tmp/active-update-verification.json"),JSON.stringify(fixture,null,2));console.log(JSON.stringify(fixture));
}
main().catch(e=>{console.error(e);process.exitCode=1});
