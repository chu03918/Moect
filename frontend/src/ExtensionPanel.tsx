import * as React from 'react'
import * as JSX from 'react/jsx-runtime'
import * as dialog from '@/components/ui/dialog'
import * as button from '@/components/ui/button'
import * as date from '@/components/ui/date-range-picker'
import * as loader from '@/components/ui/loader'
import * as pill from '@/components/ui/pill-dropdown'
import * as choices from '@/components/ui/batch-selection-checkbox'
import * as toggle from '@/components/ui/switch'
import * as segment from '@/components/ui/segmented-control'
import * as native from './native'
import {toast} from '@/components/ui/toast'
import type {Plugin} from './PluginsPage'

// Radix portals leave the panel's DOM tree. Retain the isolated CSS scope on
// nested dialogs and dropdown menus without affecting unrelated application UI.
const scopedDialog={...dialog,DialogContent:React.forwardRef<HTMLDivElement,React.ComponentPropsWithoutRef<typeof dialog.DialogContent>>(
  (props,ref)=><dialog.DialogContent {...props} ref={ref} data-moect-extension=""/>)}
const scopedPill={...pill,PillDropdown:(props:React.ComponentProps<typeof pill.PillDropdown>)=>
  <pill.PillDropdown {...props} menuClassName={'moect-extension-menu '+(props.menuClassName||'')}/>}
const sdk=Object.freeze({react:React,'react/jsx-runtime':JSX,'./native':native,
  'dialog':scopedDialog,'button':button,'date-range-picker':date,'loader':loader,
  'pill-dropdown':scopedPill,'batch-selection-checkbox':choices,'switch':toggle,'segmented-control':segment})
type Target='app'|'annual'
type Group='ai'|'media'|'tool'|'festival'
type Args={item:Plugin;scope:string;shape?:dialog.DialogTriggerShape;close:()=>void;open:boolean}
type Scene={mount:(target:HTMLElement,key:string,options:{surface:Target,dark:boolean})=>()=>void}
type Resource={Panel?:React.ComponentType<Args>;scene?:Scene;css:string}
type ScriptTag=HTMLScriptElement & {bridge?:typeof sdk;component?:any}
const invalid='插件界面校验失败，请检查更新或重新安装插件。'

// The native service verifies the publisher signature, package membership,
// entitlement and enabled state on every open. Verify the exact bytes again
// across the bridge. Never execute data from a catalog, manifest, URL or DOM.
async function load(id:string,version:string,group:Group,signal:AbortSignal,runtimeKey?:string):Promise<Resource|undefined> {
  const result=await native.call('plus_component',{id})
  if(signal.aborted)return
  if(result===null&&group==='festival')return // Original, palette-only theme.
  if(result?.group!==group||!version||result.version!==version||runtimeKey!==undefined&&result.runtimeKey!==runtimeKey)
    throw Error('插件版本已变化，请刷新插件列表后重试。')
  const {script,css,sha256}=result
  if(typeof script!=='string'||!script||typeof css!=='string'||typeof sha256!=='string'||
      !/^[0-9a-f]{64}$/i.test(sha256)||!crypto.subtle)throw Error(invalid)
  const digest=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(script))
  if(signal.aborted)return
  const hex=Array.from(new Uint8Array(digest),v=>v.toString(16).padStart(2,'0')).join('')
  if(hex!==sha256.toLowerCase())throw Error(invalid)
  const entry=await execute(script,group,signal)
  if(signal.aborted)return
  if(group==='festival'){
    if(typeof entry?.mount!=='function')throw Error(invalid)
    return {scene:entry,css}
  }
  if(typeof entry!=='function')throw Error(invalid)
  return {Panel:entry,css}
}

// Each script executes synchronously inside its own closure. Only that tag
// carries the SDK, so overlapping requests cannot exchange their exports.
// A cancelled, already queued script has no bridge and exits before executing.
function execute(source:string,group:Group,signal:AbortSignal){
  return new Promise<any>((resolve,reject)=>{
    const node=document.createElement('script') as ScriptTag
    node.bridge=sdk
    const code=[';((slot)=>{if(!slot?.bridge)return;window.MoectRuntime=slot.bridge;try{\n',
      source,'\nslot.component=',group==='festival'?'window.MoectFestival':'MoectPanel.default',
      ';}finally{delete window.MoectRuntime;delete window.MoectFestival}})(document.currentScript)']
    const url=URL.createObjectURL(new Blob(code,{type:'text/javascript'}))
    function finish(error?:Error){
      clearTimeout(timer)
      signal.removeEventListener('abort',cancel)
      const value=node.component
      delete node.component
      delete node.bridge
      node.onload=node.onerror=null
      node.remove()
      URL.revokeObjectURL(url)
      if(error)reject(error)
      else resolve(value)
    }
    const cancel=()=>finish()
    const timer=window.setTimeout(()=>finish(Error('插件界面加载超时，请重试。')),10000)
    signal.addEventListener('abort',cancel,{once:true})
    node.onload=()=>finish()
    node.onerror=()=>finish(Error(invalid))
    try{
      node.src=url
      document.head.append(node)
    }catch{finish(Error(invalid))}
  })
}

function notify(id:string,e:unknown){
  toast.error('插件界面暂不可用',{id:'component-'+id,description:e instanceof Error?e.message:invalid})
}

// The resource lifetime belongs to this one mounted view. No global cache
// across IDs, versions, activation changes or visits. Keep exit styles only
// until Radix has closed the dialog.
function useResource(id:string,version:string,group:Group,active:boolean,close?:()=>void,runtimeKey?:string) {
  const [current,setCurrent]=React.useState<{key:string;asset:Resource}>()
  const key=JSON.stringify([id,version,group,runtimeKey])
  const dismiss=React.useRef(close)
  dismiss.current=close
  React.useLayoutEffect(()=>{
    if(!active){
      if(group==='festival')setCurrent(undefined)
      return
    }
    const controller=new AbortController()
    const {signal}=controller
    const abort=()=>controller.abort()
    window.addEventListener('pagehide',abort,{once:true})
    void load(id,version,group,signal,runtimeKey).then(asset=>{
      if(!signal.aborted&&asset)setCurrent({key,asset})
    }).catch(e=>{
      if(!signal.aborted){notify(id,e);dismiss.current?.()}
    })
    return ()=>{abort();window.removeEventListener('pagehide',abort)}
  },[key,id,version,group,active,runtimeKey])
  return current?.key===key?current.asset:undefined
}

class PanelBoundary extends React.Component<React.PropsWithChildren<Pick<Args,'close'|'item'>>> {
  state={failed:false}
  static getDerivedStateFromError(){return {failed:true}}
  componentDidCatch(){
    notify(this.props.item.id,Error('插件界面出现异常，请检查插件更新。'))
    this.props.close()
  }
  render(){return this.state.failed?null:this.props.children}
}

export default function ExtensionPanel(props:Args){
  const {item,close,open}=props
  const group=item.type==='media'||item.type==='tool'?item.type:'ai'
  const asset=useResource(item.id,item.version,group,open,close,item.runtimeKey)
  const Panel=asset?.Panel
  return Panel?<PanelBoundary close={close} item={item}>
    {asset.css&&<style>{asset.css}</style>}
    <Panel {...props}/>
  </PanelBoundary>:null
}

export function useScene(id:string|undefined,dark:boolean,surface:Target,ref?:React.RefObject<HTMLElement|null>){
  const [key,version]=(id||'').split('/')
  const asset=useResource(key,version,'festival',!!key)
  React.useLayoutEffect(()=>{
    if(!asset?.scene||!key)return
    const target=ref?ref.current:document.querySelector<HTMLElement>('.companion-button')??document.querySelector<HTMLElement>('.nav-theme-art')
    if(!target?.isConnected)return
    const style=document.createElement('style')
    try{
      if(asset.css){style.textContent=asset.css;document.head.append(style)}
      const dispose=asset.scene.mount(target,key,{surface,dark})
      return ()=>{
        style.remove()
        try{dispose()}catch(e){notify(key,e)}
      }
    }catch(e){style.remove();notify(key,e)}
  },[key,dark,surface,ref,asset])
}
