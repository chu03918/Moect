"""First-party component ABI. A store receipt alone never grants code execution.

The independent code signer is trusted as highly as the application publisher.
Non-executable recipes, local themes and public ZIPs never enter this loader.
"""
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import json
import threading
import types

from Cryptodome.PublicKey import ECC
from Cryptodome.Signature import eddsa
# Standard ABI imports must also be discovered in a frozen application.
# Everything below is a generic host dependency, never an extension payload.
def _runtime_dependencies():
    import importlib.util, multiprocessing, ctypes, array, webbrowser
    from . import discovery_knowledge, discovery, incremental_media, incremental, share_text

from .paths import is_link
from .plugin_spec import _unique

PUBLIC_KEY = '-----BEGIN PUBLIC KEY-----\nMCowBQYDK2VwAyEAhXTLiAQ7xoYVIaTMgLJ68uwkdxNGDFzQVSPTTNuAEJU=\n-----END PUBLIC KEY-----\n'
ABI = 'moect-runtime/1'
SCHEMA = 'moect-extension/2'
LIMIT = 8 * 1024 * 1024
GROUPS = {'tool':'tool','assistant':'ai', 'reply':'ai', 'knowledge':'ai', 'media':'media', 'theme':'festival'}
FILES = {'tool':{'tool.py','panel.js','panel.css'},
         'ai':{'assistant.py','local_bge.py','ollama_setup.py','panel.js','panel.css'},
         'media':{'media_archive.py','panel.js','panel.css'},
         'festival':{'festival.js','theme_skins.py','theme_motion.py'}}
UPGRADE = '请先更新该插件，已保存的设置将继续保留。'
INVALID = '独立组件校验失败，请重新下载该插件。'
_current = ContextVar('moect_component', default=None)


def _verify(raw):
    if not 64 < len(raw) <= LIMIT:
        raise ValueError(INVALID)
    key=ECC.import_key(PUBLIC_KEY)
    if key.has_private() or key.curve!='Ed25519':
        raise ValueError(INVALID)
    eddsa.new(key,'rfc8032').verify(raw[64:],raw[:64])
    value=json.loads(raw[64:],object_pairs_hook=_unique)
    if (not isinstance(value,dict) or set(value)!={'name','abi','id','type','version','files'}
            or value['abi']!=ABI or not isinstance(value['type'],str)
            or value['type'] not in GROUPS or GROUPS[value['type']]!=value['name']
            or not isinstance(value['files'],dict) or set(value['files'])!=FILES[value['name']]
            or not all(isinstance(text,str) and text.strip() and '\x00' not in text
                       for text in value['files'].values())):
        raise ValueError(INVALID)
    return value


class Package:
    """Immutable signed bytes are retained for running jobs. No path-based imports."""
    def __init__(self,raw,info):
        self.raw=raw
        self.name=info['name']
        self.ident=info['id']
        self.version=info['version']
        self.files=info['files']
        self.loaded={}
        self._lock=threading.RLock()

    @contextmanager
    def bind(self):
        token=_current.set(self)
        try:
            yield self
        finally:
            _current.reset(token)

    def __deepcopy__(self,memo):
        return self

    def load(self,filename):
        if filename not in self.files or not filename.endswith('.py'):
            raise ValueError(INVALID)
        # Cache only within this signed installation. Separate profiles must
        # never share a module's mutable globals, even at the same version.
        with self._lock:
            if filename not in self.loaded:
                result=types.ModuleType('core._signed_'+filename[:-3])
                result.__package__='core'
                code=compile(self.files[filename],'<'+self.name+'/'+filename+'>','exec',dont_inherit=True)
                with self.bind():
                    exec(code,result.__dict__)
                self.loaded[filename]=result
            return self.loaded[filename]

    def check(self):
        # Resolve all Python imports before replacing a working installation.
        for filename in self.files:
            if filename.endswith('.py'):
                self.load(filename)
        if self.name=='festival' and '</script' in self.files['festival.js'].lower():
            raise ValueError(INVALID)
        for file,names in {'tool.py':('call',),'assistant.py':('call','keys'),'local_bge.py':('open_model','_worker'),
                           'ollama_setup.py':('call',),'media_archive.py':('MediaArchive',),
                           'theme_motion.py':('archive_css','layers'),'theme_skins.py':('skin',)}.items():
            if file in self.files and any(not callable(getattr(self.loaded[file],n,None)) for n in names):
                raise ValueError(INVALID)


def read(directory,spec,*,check=False):
    if spec.get('schema')!=SCHEMA:
        return None
    from .plus_catalog import receipt
    from .plugin_access import _read
    try:
        if (not spec.get('paid') or spec.get('preview') or receipt(json.loads(spec['receipt']))!=spec
            or directory.resolve()!=directory or is_link(directory)):
            raise ValueError(INVALID)
        size,digest=spec['files']['component.mext']
        raw=_read(directory/'component.mext',LIMIT)
        if len(raw)!=size or hashlib.sha256(raw).hexdigest()!=digest:
            raise ValueError(INVALID)
        info=_verify(raw)
        if any(info[field]!=spec[field] for field in ('id','type','version')):
            raise ValueError(INVALID)
        result=Package(raw,info)
        if check:
            result.check()
        return result
    except Exception as e:
        raise ValueError(INVALID) from e


def current_key():
    pkg=_current.get()
    return pkg.ident+'/'+pkg.version if pkg else ''


def source():
    return _current.get().raw


def embedding_worker(signed,pipe,root,spec):
    # spawn cannot import dynamically compiled functions. Verify in the child too.
    pkg=Package(signed,_verify(signed))
    if pkg.name!='ai':
        raise ValueError(INVALID)
    with pkg.bind():
        pkg.load('local_bge.py')._worker(pipe,root,spec)


def module(group,filename):
    pkg=_current.get()
    if not pkg or pkg.name!=group:
        raise ValueError(INVALID)
    return pkg.load(filename)


def recipe_provider(manager):
    # A stable choice even when filesystem order changes on restart.
    from .online_protocol import version
    return max((pkg for key,pkg in manager.components.items()
                if pkg.name=='ai' and manager.enabled(key)),
               key=lambda pkg:(version(pkg.version),pkg.ident),default=None)


def component(manager,key):
    if not isinstance(key,str):
        raise ValueError(UPGRADE)
    manager._require(key)
    pkg=manager.components.get(key)
    kind=manager.active[key].get('type')
    if pkg and pkg.name==GROUPS.get(kind):
        return pkg
    if kind=='theme':
        return None
    # Public AI recipes carry no code. Use only an independently verified, enabled
    # AI runtime. A recipe itself can never assign the entry point or permissions.
    if not manager.active[key].get('paid') and GROUPS.get(kind)=='ai':
        pkg=recipe_provider(manager)
        if pkg:
            manager._require(pkg.ident)
            return pkg
        raise ValueError('请先安装并启用一个可用的 AI 插件，再运行此配方。')
    raise ValueError(UPGRADE)


def frontend(service,key):
    with service.lock:
        pkg=component(service.plugins,key)
        if not pkg:
            return None
        script=pkg.files['festival.js' if pkg.name=='festival' else 'panel.js']
        return dict(group=pkg.name,version=service.plugins.active[key]['version'],runtimeVersion=pkg.version,
                    runtimeKey=pkg.ident+'/'+pkg.version,script=script,
                    sha256=hashlib.sha256(script.encode()).hexdigest(),css=pkg.files.get('panel.css',''))


def dispatch(service,action,data):
    from contextlib import ExitStack
    key=data.get('id')
    with ExitStack() as stack:
        with service.lock:
            # Public task labels are metadata. Reading them never runs a model.
            manager=service.plugins
            if action=='plus_options' and isinstance(key,str):
                spec=manager.active.get(key,{})
                if (not spec.get('paid') and GROUPS.get(spec.get('type'))=='ai'
                        and not recipe_provider(manager)):
                    tasks=manager.recipe(key)['tasks']
                    return dict(tasks=[row[0] for row in tasks],providers=[],runtimeKey='')
            pkg=component(manager,key)
            if not pkg or pkg.name!=('tool' if action=='plus_tool' else 'ai'):
                raise ValueError(UPGRADE)
            stack.enter_context(service.plugins.reading(pkg.ident))
        with pkg.bind():
            if pkg.name=='tool':
                return pkg.load('tool.py').call(service,action,data)
            file='ollama_setup.py' if action.startswith('plus_ollama_') else 'assistant.py'
            return pkg.load(file).call(service,action,data)


def discard_preview(service):
    saved=getattr(service,'_ai_preview',None)
    if not saved:
        return
    service._ai_preview=None
    saved['cancelled']=True
    sock=saved.get('socket') or getattr(saved.get('connection'),'sock',None)
    if sock:
        try:
            import socket
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


def invalidate(manager,changed=None,*,closing=False):
    # Called under the service lock. Never keep an approved request across a
    # change of provider, revision, or entitlement, even for a public recipe.
    service=manager.service
    def stale(key,provider):
        if closing or key==changed or not manager.enabled(key):
            return True
        if not manager.active[key].get('paid'):
            pkg=recipe_provider(manager)
            return not pkg or (provider and provider!=pkg.ident+'/'+pkg.version)
        return False
    saved=getattr(service,'_ai_preview',None)
    if saved and stale(saved.get('ident'),saved.get('runtimeKey')):
        discard_preview(service)
    job=getattr(service,'_ollama_download',None)
    if job and (closing or stale(job.ident,getattr(job,'runtimeKey',None))):
        if job.progress.get('running'):
            job.cancel()
        service._ollama_download=None


def credentials(service,clear):
    # This control must work even if there are no plugins or the license expired.
    with service.lock:
        root=service.plugins.access.path
        paths=[root/('ai-'+k+'.bin') for k in ('deepseek','ollama','qwen','moonshot','openai','silicon')]
        if clear:
            if root.resolve()!=root or is_link(root):
                raise ValueError('密钥目录不可用。')
            saved=getattr(service,'_ai_preview',None)
            if saved and saved.get('provider')!='ollama':
                discard_preview(service)
            service._ai_session={}
            for path in paths:
                path.unlink(missing_ok=True)
        return {'stored':bool(getattr(service,'_ai_session',{})) or any(p.is_file() for p in paths)}


class IdleMedia:
    running=None
    def pending(self): return False
    def activity(self): return False,False
    def tick(self): return 60
    def relocate(self,*_): pass
    def refreshed(self): pass
    def suspend(self,*_,**__): pass
    def call(self,*_): raise ValueError(UPGRADE)


def media(scheduler):
    pkg=scheduler.s.plugins.components.get('plus-media')
    if not pkg or not scheduler.s.plugins.enabled('plus-media'):
        return IdleMedia()
    try:
        return pkg.load('media_archive.py').MediaArchive(scheduler)
    except Exception:
        state=scheduler.s.plugins.states['plus-media']
        state.update(enabled=False,supported=False,incompatibility='归档组件加载失败，请更新或回退该插件。')
        return IdleMedia()
