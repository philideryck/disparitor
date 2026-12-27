"""Télécharge les modèles d'IA et les réduit au format .pack lu par src/travail.js.

    pip install onnx onnxruntime numpy && python3 outils/preparer_modeles.py

Les gros noyaux sont stockés en 8 bits avec une échelle par canal, puis remis en flottants au chargement :
environ quatre fois moins lourd, pour un écart moyen d'un niveau de couleur sur 255 (LaMa).

Vitesse sur un petit processeur : LaMa travaille en 256 px (sa taille d'entraînement, quatre fois moins de calcul qu'en 512) et
SlimSAM existe en quatre tailles qui partagent les mêmes poids : 224 et 448 (gros plans, pour le suivi), 672 (image entière) et 1024 (carte graphique).
"""
import json, os, tempfile, urllib.request
import numpy as np, onnx, onnxruntime as o
from onnx import numpy_helper as nh

HF = 'https://huggingface.co/'
SOURCES = {
  'lama': HF + 'Carve/LaMa-ONNX/resolve/main/lama_fp32.onnx',  # Apache-2.0
  'migan': HF + 'andraniksargsyan/migan/resolve/main/migan.onnx',  # MIT
  'sam_enc': HF + 'Xenova/slimsam-77-uniform/resolve/main/onnx/vision_encoder.onnx',  # Apache-2.0
  'sam_dec': HF + 'Xenova/slimsam-77-uniform/resolve/main/onnx/prompt_encoder_mask_decoder.onnx',
  'texte_det': HF + 'PaddlePaddle/PP-OCRv5_mobile_det_onnx/resolve/main/inference.onnx',  # Apache-2.0
  'texte_lec': HF + 'PaddlePaddle/latin_PP-OCRv5_mobile_rec_onnx/resolve/main/inference.onnx',  # Apache-2.0
}
LETTRES = SOURCES['texte_lec'].replace('.onnx', '.yml')  # l'alphabet du modèle de lecture
SORTIE = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'modeles')
os.makedirs(SORTIE, exist_ok=True)
TMP = tempfile.mkdtemp()

def telecharger(m):
  f = os.path.join(TMP, m + '.onnx')
  urllib.request.urlretrieve(SOURCES[m], f)
  return f

# Dimensions figées : le graphe se simplifie et tourne mieux.
def figer(M,sh):
  del M.graph.value_info[:]
  poids={t.name for t in M.graph.initializer}  # certains modèles déclarent leurs constantes comme des entrées
  for i in [i for i in M.graph.input if i.name in poids]: M.graph.input.remove(i)
  for i in M.graph.input:
    if i.name in sh:
      for k,(d,v) in enumerate(zip(i.type.tensor_type.shape.dim,sh[i.name])):
        if v: d.ClearField('dim_param'); d.dim_value=v
        else: d.ClearField('dim_value'); d.dim_param=f'libre{k}' if i.name=='x' else 'libre'
def constantes(M):
  for n in M.graph.node:
    if n.op_type=='Constant': yield n, nh.to_array(n.attribute[0].t), (lambda v,n=n: n.attribute[0].t.CopyFrom(nh.from_array(v)))
def reduire(a,n): # table (1, h, w, c) ramenée à n x n par moyenne de surface
  h=a.shape[1]; P=np.zeros((n,h),np.float64)
  for i in range(n):
    for k in range(h): P[i,k]=max(0,min((i+1)*h/n,k+1)-max(i*h/n,k))*n/h
  return np.einsum('ih,jw,bhwc->bijc',P,P,a.astype(np.float64)).astype(np.float32)
def sam_enc(M,N): # l'encodeur est exporté pour 1024 px : on adapte ses tables de position
  g=N//16
  for t in M.graph.initializer:
    if t.name=='vision_encoder.pos_embed' and g!=64: t.CopyFrom(nh.from_array(reduire(nh.to_array(t),g),t.name))
    elif t.data_type==7 and nh.to_array(t).tolist()==[1,14,127]: t.CopyFrom(nh.from_array(np.array([1,14,2*g-1]),t.name))
  for n,a,poser in constantes(M):
    if a.dtype==np.int64 and a.tolist()==[-1,127]: poser(np.array([-1,2*g-1]))
    if n.name=='/shared_image_embedding/Constant': c=(2*(np.arange(g)+.5)/g-1).astype(np.float32); poser(np.stack(np.meshgrid(c,c),-1))
  for x in M.graph.output:
    d=x.type.tensor_type.shape.dim; d[2].dim_value=d[3].dim_value=g
  figer(M,{'pixel_values':[1,3,N,N]})
def sam_dec(M,_): # accepte une empreinte de n'importe quelle taille
  for n,a,poser in constantes(M):
    if n.name in('/prompt_encoder/Constant_20','/prompt_encoder/Constant_21'): poser(np.array([1]))
  for i in (2,3): d=[x for x in M.graph.output if x.name=='pred_masks'][0].type.tensor_type.shape.dim[i+1]; d.ClearField('dim_value'); d.dim_param='libre'
  figer(M,{'input_points':[1,1,None,2],'input_labels':[1,1,None],'image_embeddings':[1,256,None,None],'image_positional_embeddings':[1,256,None,None]})
peintre=lambda M,N: figer(M,{'image':[1,3,N,N],'mask':[1,1,N,N]})
def lettres():
  import yaml
  with urllib.request.urlopen(LETTRES) as r: d=yaml.safe_load(r.read())
  open(os.path.join(SORTIE,'lettres.json'),'w',encoding='utf-8').write(json.dumps([str(c) for c in d['PostProcess']['character_dict']],ensure_ascii=False))
def texte_det(M,_): figer(M,{'x':[1,3,None,None]})
def texte_lec(M,_): figer(M,{'x':[1,3,48,None]}); lettres()
VARIANTES={'texte_det':(texte_det,[0]),'texte_lec':(texte_lec,[0]),'lama':(peintre,[256,512]),'migan':(peintre,[512]),'sam_enc':(sam_enc,[224,448,672,1024]),'sam_dec':(sam_dec,[0])}
import sys
for m,(adapter,tailles) in VARIANTES.items():
  if len(sys.argv)>1 and m not in sys.argv[1:]: continue
  f=telecharger(m); seen={};tens=[];blob=bytearray();off=0;graphes=[]
  for N in tailles:
    M=onnx.load(f); M.ir_version=max(8,M.ir_version); adapter(M,N); onnx.save(M,TMP+'/x.onnx')
    so=o.SessionOptions(); so.graph_optimization_level=o.GraphOptimizationLevel.ORT_ENABLE_BASIC; so.optimized_model_filepath=TMP+'/y.onnx'
    so.log_severity_level=3
    o.InferenceSession(TMP+'/x.onnx',so,providers=['CPUExecutionProvider'])
    M=onnx.load(TMP+'/y.onnx'); g=M.graph; keep=[]
    for t in g.initializer:
      a=nh.to_array(t)
      if a.dtype!=np.float32 or a.size<256: keep.append(t); continue
      h=(a.shape,a.tobytes())
      if h not in seen:
        seen[h]=off; off+=a.nbytes
        r=a.reshape(a.shape[0],-1) if a.shape[0]>1 and a.ndim>1 else a.reshape(-1,256) if a.size%256==0 else a.reshape(1,-1)
        s=np.abs(r).max(1)/127; s[s==0]=1
        q=np.round(r/s[:,None]).astype(np.int8); err=np.sqrt(((q*s[:,None]-r)**2).mean()/(r**2).mean())
        # Seuls les gros noyaux passent en 8 bits : les tables de Fourier et les petits tenseurs y sont trop sensibles.
        mode='q8' if a.size>20000 and err>0 and ('filter_const' not in t.name) else 'f32'
        if m=='migan' and a.shape==(512,512): mode='q8'
        tens.append(dict(n=a.size,r=r.shape[0],m=mode,o=len(blob)))
        blob+= (a.tobytes() if mode=='f32' else s.astype('<f4').tobytes()+q.tobytes())
        while len(blob)%4: blob.append(0)
      n=onnx.TensorProto(); n.name=t.name; n.data_type=1; n.dims.extend(t.dims); n.data_location=1
      for k,v in dict(location='w.bin',offset=str(seen[h]),length=str(a.nbytes)).items():
        x=n.external_data.add(); x.key=k; x.value=v
      keep.append(n)
    del g.initializer[:]; g.initializer.extend(keep); graphes.append(M.SerializeToString())
  hd=json.dumps(dict(graphes={str(N):len(b) for N,b in zip(tailles,graphes)},total=off,t=tens),separators=(',',':')).encode()
  hd+=b' '*((-(len(hd)+4))%4); gb=b''.join(graphes); pad=(-len(gb))%4
  out=len(hd).to_bytes(4,'little')+hd+gb+b'\0'*pad+bytes(blob)
  open(os.path.join(SORTIE,f'{m}.pack'),'wb').write(out)
  print(f'{m}.pack', round(len(out)/1e6,1), 'Mo')
