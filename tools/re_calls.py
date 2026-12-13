#!/usr/bin/env python3
"""RE helper (v0.5.0 research): disassemble a function of exefs/main (Build ID F87FC607...) and annotate BL/B targets
with IL2CPP method names from script.json and string literals. Usage: re_calls.py <rva hex> [max_insns] [--all]"""
import json, struct, sys, bisect, re
W='/workspace/bdsp-randomizer/work'
from capstone import *
txt=open(W+'/main_text.bin','rb').read(); img=open(W+'/main_image.bin','rb').read()
sj=json.load(open(W+'/dump/script.json'))
M=sorted((m['Address'],m['Name']) for m in sj['ScriptMethod']); A=[a for a,_ in M]; N=dict(M)
sl={int(e['address'],16):e['value'] for e in json.load(open(W+'/dump/stringliteral.json'))}
md=Cs(CS_ARCH_ARM64,CS_MODE_ARM)
a=int(sys.argv[1],16); n=int(sys.argv[2]) if len(sys.argv)>2 else 400; full='--all' in sys.argv
regs={}
for ins in md.disasm(txt[a:a+n*4],a):
    s=f'{ins.address:08x}  {ins.mnemonic} {ins.op_str}'
    note=''
    if ins.mnemonic in ('bl','b') and ins.op_str.startswith('#'):
        t=int(ins.op_str[1:],16)
        if t in N: note=N[t]
        elif ins.mnemonic=='bl':
            i=bisect.bisect_right(A,t)-1; note=('in '+M[i][1]) if i>=0 and t-M[i][0]<0x2000 else ''
    if ins.mnemonic=='adrp':
        r,imm=ins.op_str.split(', '); regs[r]=int(imm.lstrip('#'),16)
    mm=re.match(r'(\w+), \[(\w+), #(0x[0-9a-f]+)\]$',ins.op_str)
    if ins.mnemonic=='ldr' and mm and mm.group(2) in regs:
        ad=regs[mm.group(2)]+int(mm.group(3),16)
        v=struct.unpack_from('<Q',img,ad)[0] if ad+8<=len(img) else 0
        if v in sl: note='"'+sl[v]+'"'
    if full or note or ins.mnemonic in ('ret','br','blr','cbz','cbnz','tbz','tbnz') or ins.mnemonic.startswith('b.') or 'str' in ins.mnemonic or 'ldr' in ins.mnemonic:
        print(s+('   ; '+note if note else ''))
    if ins.mnemonic=='ret' and not full and '--noret' not in sys.argv: break
