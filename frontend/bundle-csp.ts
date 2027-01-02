import {createHash,randomBytes} from 'node:crypto'
import type {Plugin} from 'vite'

// Authorize the single, fixed entry import. Only code loaded by this root may
// request further scripts (Qt bridge and in-memory, publisher-signed panels).
// No plugin hashes, blob: allowlist or executable inline policy in the host.
export function desktopCsp():Plugin {
  return {
    name:'moect-desktop-csp',
    transformIndexHtml:{
      order:'post',
      handler(html,ctx){
        const source="script-src 'self' qrc:;"
        if(!html.includes(source))throw Error('Missing desktop script policy')
        if(ctx.server){
          // Vite injects its refresh preamble and HMR client only in development.
          const nonce=randomBytes(24).toString('base64')
          return html.replaceAll('<script ','<script nonce="'+nonce+'" ')
            .replace(source,"script-src 'nonce-"+nonce+"' 'strict-dynamic';")
            .replace("connect-src 'none';","connect-src 'self' ws://localhost:* ws://127.0.0.1:*;")
        }
        const entry=/<script type="module" crossorigin src="(\.\/assets\/[A-Za-z0-9._-]+\.js)"><\/script>/
        const found=html.match(entry)
        if(!found||html.match(/<script\b/g)?.length!==1)throw Error('Expected one local entry point')
        // A static ESM import inherits parser-inserted status in Chromium.
        // Append the trusted entry from the pinned bootstrap instead.
        const boot='const s=document.createElement("script");s.type="module";s.src='+JSON.stringify(found[1])+';document.head.append(s)'
        const pin=createHash('sha256').update(boot).digest('base64')
        return html.replace(source,"script-src 'sha256-"+pin+"' 'strict-dynamic';")
          .replace(found[0],'<script type="module">'+boot+'</script>')
      }
    }
  }
}
