"""Three small programs made for the tests, as DXC compiles them to DXIL: a pixel, a hull and a compute program."""
import base64
import zlib

PIXEL_SOURCE = '''cbuffer Look : register(b0) { float4 _Before[2]; float4 _Tones[4]; float _After; };
Texture2D<float4> _MainTex : register(t0); SamplerState sampler_MainTex : register(s0);
float4 main(float2 uv : TEXCOORD0, bool front : SV_IsFrontFace) : SV_Target
{
    uint k = (uint)(uv.x * 4);
    float4 c = _MainTex.Sample(sampler_MainTex, uv) * _Tones[k] + _Tones[3 - k];
    if (front) c += _Tones[(uint)(uv.y * 4) - 1];
    return c + QuadReadAcrossX(uv.x) * _After;
}'''
PIXEL = zlib.decompress(base64.b85decode(
    'c-n0i3s4hhdN;f5CSeJS;m)N5*oeiT)CL5F2E4qCK|&2;Jv^Cn0~M(bTzCuxv@@FrY-(ehA~!|!yx{A&o6Z#<y`I*w0fMF+*3h9>>~UUHq@Lro'
    '8TC4FchkFnA=v2LH~IeW@qe%X@%<Zpg;obW12DkjVhF+j%?D@%H~{cIz}sN*dw}JJVx^EbRxkJzmv78w02KffM&cNwVj_za`9W6}p`u96d4v~q'
    'TQ^kbHgDddhsw9@EN(J1{-VCwV5!~(Z3cOABDRZp6cMV9$`c=<z<sNwardrf$Xvcn83r09^#9?%0C*~Z`QOvPN2MaGi-x$U9g7CZGpk;NMStR{'
    'CH~+~M)5GDg^;L(FszA#;pkJ+lSpKx@liSApUG*|lp7NxeC<nlJL<bW`S<FJr0dw96#e>&V$)Hujr_^20J(UXFMzMZ3G`Z>@1`6Sn+oP)?eu*8'
    'Qh>NE{asA}Eyl>4f-cxeJRc)WN=4tQVyO)RZC9+;Pv#`%3#k%uPL<2(Nu+fK*C{9|M>}nlcoNe6W=)yReamt80Ge&U%BY2tOm>I(Bf!;y{y1lt'
    'XA!zi*~v3$kf<LjrWW>7YG<^xNyuML=uH}IBcM6UTq63_4pf?c(g}t;&OT4#5|i5<>-3w*qk}@V2ol#oGeRHpHk5fqP3kqCGQv)~?DR<r(vTzS'
    '(bD0&n<sU~?>8A&WzUV&ov5NZZQk3*ZarM_K)(DZXs<<X4kmWWWxIi%cG-?;3BTFgJYk)aen)m)uiJWN$)TN7YnOFeC~<azL^C1Nm<diH96G+2'
    'W+)p~v&YfEaMm8K&5Ha?f$#Tn?H;btgKP;Q`xIP*mwVlVuUFzNt(?`1uZ578!iX}A6a^hEM!dC$+v(-@vs|MZ&OSuB5tVbeaLkb$)E0!0q6tS~'
    'w?pO;q)qAy+(^+SM`74jFfgogB1Ho*6||+XwlrGv7gq`Vg6MqurmJPa&>M(tU2(Zybm+QZ>>Qb(f~7Wr-Cs!02-Ozx{5_E-Hu|_`hFe?9wbdek'
    'kNdzZsS8Tl!3f2-EAd7z-bCYd9!bL@)A~fi;JiT)`+JmGiyCid@a7;kL*gw9N=5?41<M&Q<;8(bU5Jkpi7>Cx9gDikorM_rq(6u@l77-q)I){('
    '$$OxjZe!=$l?Nsug<(1(_&l6Iz(fRAemw^DEymu?+a&OJDYYjtDZ%7%i!wG|L3PVEF{qb1;9V{*@Dihr16>rXuy0WuT%z!3y=NiVrZ@_F8!$F-'
    '=52dxD%9G41Qgf?vhM-0o<mF?gFvd!qpD+@RLGfChmMr&YeEh;T!1xwv8p5c-d$O>Qrx@pU%eM>ZP_JFvDGCvNK}dn4%6hPn1#*|I?rk-LTqhH'
    '#{57^*~r+{SyI$~gC?(aI?X?}Q`FE6vQX+&1~P>DbFln)2aSm)Nt4u>9b8N6KP3HXC|R%<f#Hcf4ehAYc}hu?)$ge2O-}gTviJLbvm*1jNDG&e'
    '2WoX{6DfYpuFg+Jvq?u>?08!m<s2k2|2nMs^!t~)X57;^r|!9ju8d{~M{+faev!7Uj`TB=1H>){+YMp0O7CF!)F5UfCfHBAzgYT8&(!v$zoLBu'
    'z#b$&7H6j}4R&@g$Om!0Q1TQz8)9@Mp4^$|K^VIko5XBhN8HGjYw$MwmC4BmUsZk{7@fLz8rA$Lr*P@VITtRRU-wZaJnkf}kF0iI`@N}t6Eh(n'
    'ZaS=sO<#3rZ+rTx>LW|&U4d}r^ytjZ`_orOXHKI(P2qjdpZ$3G+02W|i)S-6+c@I-sj-7Eua3X}!nK3-^_$H2{CV+TqcuWS=D#JYNra1Bx_sxb'
    'Tg&2Yt$0&U12F@||AUk~W+iI~ZR*fq%4dDD8fDD9nIm}&DGKO{K>Llgx|^-|J|W&_<g8Y_-HPxnO>;?O36cjM$t`7ky)ynzSQ0i%){y>`n{wHt'
    'JY~p|TBCeZb;+R$>I%*yg`kI>h-xgH*uvoZYVmcoTq77+&g$W;4Bn!^TV`WG*w<NZr;ux)xJK}-^w_e#2}`~SN&e}RJWwK4fj-%EpKNS?oU+J9'
    '<ubo5Wz>TG*`q56=n8t~$3G6|ckA+9h^l+|MUeDAcGU!;8W<-0a(urPX;*M9ESEH{lgx&&X<G7i2>XtdJoHI!dE&n{$3Ip&YymiJO3kMjvZU|~'
    '-<u7fk<tLI8HjuD+rrDFd4ooO3L&1iK!Ta2AJyTXTjxHz6Po~=^upX>ZG|tl^75nEw-BQ0kr_Ope-N35@2cMUB;QA`jnA74)a`)h4agYc-W}kM'
    '26^`q=uwsv7{_hpjbAK%S?`^AJns&Z1e*(4Kn+&@9Yb|lWaOX1s|O)-8K&<ZBGfm2St(Ea`3*d%G(h}UV37YFr(+_>&R9Ea4R8D{r^*A-LhL<C'
    '7E7`4ng!`gimsrXnuuh4j;^M$uX3hHH%z&y<&e;B8^pv(9{9_MG>(-db!%pNJb|wTRR$szLI*>yIWjaZO<53%Ted4#4jH6QCf7n5q^>@99-H7m'
    'AdS*{+qcI)?u4jP5)chlN@MAXb5vj8s&K=4gW}<Dm28zi1gS})zX)=yqDqDAI4Y+~Dd#v^rR-qe$wc>?<e_RY{Oj$QJnT+K<|@^un3G_EI9Q<i'
    'SAt}>M%hb3Cq!ChuTpqI<Y!PMEuEUB27OnB*!pwmka~ng8Hm_Q7$MB}l;9eKS(?&+Xa=vkI1=#-d#YcP<<3Ca7{~rBb*Ne(NJ}PXDVuM%pN2u9'
    '-8-p{%0Nd2Z6KC_T~N<;lm$8}Ydb8_(=ip~Q`2<E!c+f0v=9})'))

HULL_SOURCE = '''struct P { float4 p : INTERNALTESSPOS; float2 uv[2] : TEXCOORD0; };
struct F { float e[3] : SV_TessFactor; float i : SV_InsideTessFactor; };
F con(InputPatch<P, 3> a, uint id : SV_PrimitiveID) { F f; f.e[0] = f.e[1] = f.e[2] = a[0].uv[1].x * 8; f.i = id; return f; }
[domain("tri")] [partitioning("pow2")] [outputtopology("triangle_ccw")] [outputcontrolpoints(3)] [patchconstantfunc("con")] [maxtessfactor(16)]
P main(InputPatch<P, 3> a, uint id : SV_OutputControlPointID) { P o = a[id]; o.uv[0] *= 2; return o; }'''
HULL = zlib.decompress(base64.b85decode(
    'c-oCs3s4)^72S{6l|Wh+OGyP1%nE`6lsbzbwy0pL4?h((2m}dj(^}$Z@E}JZDodD7S3*IutxN^Q9xS^KIC1MqlQD5)$9U2i@o7pExy3f|P}_}B'
    'OznQ0l)7ohlkrUZ^g+nXw9cD(_wK#t?mPFr`|fU4t6BqX88Dc>R0zU>t^iX9=0{+D9{?l*LER_>xxqBlXlZuRds;(ni4$l5K^y+=Bpi+F^z==i'
    'eG4ApM$t!cI0;9RaP4!=)lJW-bj{TUgTBE4HCMN48XB6apoTA-2=tglxQ|JM`<O)ZAdxpf04pgGZ(Q?|5@F+;MBX?NFDa3&IFf`TTks=sO~mo&'
    '8br)zcz#!Nr`1|xY9Dy1KVoV3T6;P=lYDx^^RymN(n)V4@f}3Qf51S2g&;_BnG&Py|DMPH1R!k7{oBwHZt@Xd6@&t3#s&_nqjuI7yl4v!CHB*o'
    'nVdI_s<O}|u8m4XIH|2ofk0n+c-fEIbt*%hApYz-cddEtYCG$hmBR(vtp3KTR;@15Y(|h>5b#88IF`eo!NI6C!H*^2s=W(*X)Y?71|Lk^nK!Ch'
    'WN9%{Rz3#1x%nyV%pBICHioQ5)MIICHz^ay*~0o%nc7?D7f_lS?<pu#re3Qf{293mdR3#-7aso8L6)QjYZS(6Ao8t7N{lO!(>(WjwAxf;>sn!K'
    '`+S#C9XXc+R4hMPE}KJjyv*X~zU~I%wtLDi*rxOP(%fzxDbIuQp@ZcJT`<SJ%ngd+ChoDLqPezU==dnXTKjcmJwboaGhp=W==M0eQSi(=qbJNu'
    '#2}DR`XG(>PvTYzH~WdcjR$+eW5go?OW0qM!fZ->(1;H#VRuN}7IPX2AY+kt05pk%81rgmo%jk-kLE;Dxkf7BO@r%TQ;FIO?~}?zH_&S;Cehf&'
    '#n&Ks<IV*AwJ@TL8%!}7sh2EgLXerE^ZPi`+V@$Sz&0UVFd{4Xac%+Y;>p4T8BA`0d#unYqeOX-id>jw2H&i2M4U<rG$RR5#akplB_bW59_>J9'
    'p*nvJ!moN(*q&xppl^TmC&%jdThXI^Gq7qZO>u1hXi-~HYM|(gz>L#TQg2Obum1zd;=98W6n7CbQBt<%tV+mD?Y4@r1z=q|C(%pUYURnV6<>O#'
    'VT|80I&L8OEti)C%U73KVY`%#zas&0wPh;#>zuhs9XZlDtZWfIIp>(H%aS5zz4|9iyvj;#hMDx5Tr@3W9lSoxT|qm?q`al`stfWRk9>sq?)K|6'
    'IlMz9Kh2qIG?S-I^J@F=ag2Nda|?a&&kKKX=BamQ%FfE(I6G7R+H}dqoim)daBu5~%pRg#BlP5C$qMD4&FmFkBzRIbLaT%Uj>}}0FEc00%)Axj'
    'u=3pOh^yxcWEn2%?X{V=gYVtm0fTEYHS@%w?;XAQ;`L)U#+h#Q$lbQDyx;YLbZ0*OSATdWH1+c6;om;{tI@-6e~aV)dWU_xt*3LJw!<)B8t612'
    'r-;lG^+!cNeKBYGy8+Q3Z;l6fv6@8wm8EP(ybu<53E)bvM(&>XsTtg1$E_26+&fVErzG(?LzHsWIdikwznc<w(J9feVNnRJT+~$h(8`eAH(<f{'
    'vvEhA$6~<;EvU`zu~44OPzG_&PlW08y>$BRbz)sll#&bCA4|k5lI%HCP8WSZ@!qgvNmKp~TJhd+g&S3b)&({rzP}sa+3o2ElJQvl9*YsT72vi9'
    'DPY-sjAs|y(<k)wPk0;?&f?G3iO*Jve+7wqG}^W}C0?5nhobVPN&JCCyx`3Kz=U1%Yswcj<r7hPVO~D2k$X|a`1~_~^r1_!j4Gz*xeF3}$bt?Q'
    'cx;R(^Rk9`u!^lw#NAcw-z0HANQC|Af7hpf4$i9&G)+FxDSpg(>%pfO^2^y>(|cIRTi<B9!aH+y%JhYh_omvZ+@`}=Qs;N_CPqHom-C}OM%A0M'
    '=l-D^JK&ct4Bh=l_MXAh2dsg@{v*q(fcD<d+IjP2*7jSDhfk}89qJ-=#Pe3vGt|?ci=6tIC-Cr-^OqP=+>@Ik4X+-r2{2t?&GV28_D34dM8*Cs'
    'e3q)1jQ=0Xs<ZVga7R0fV!LQi^E@mCav7DzIj;&~C?U0CXyJCwQm<wVvmh0%r{~9x8y6^8Npc0D>FrMoOX?t!g{G7if5_Q8ofWh471Mv?kTJfB'
    't$e5S*Wz>(pxfZ<NbqSIb#$8_qS#m+*3y#e6Fvp8UGT~3BOh_|Fb;@idawMTa3LOkbKImaiHFzre7ij!{z=OXX?8q(=*izydNU3V`C8XXW0Bt!'
    '%1`VrjKPy`=WR!mY!i4vk_22XNdT|z<|KfBI-2MNaBFwQCh)^6Ozg|{UkXl&sQ'))

COMPUTE_SOURCE = '''StructuredBuffer<uint> _In : register(t0); RWStructuredBuffer<uint> _Out : register(u0);
[numthreads(64, 1, 1)] void main(uint3 id : SV_DispatchThreadID) { uint v = _In[id.x]; _Out[id.x] = WaveActiveSum(v) + WavePrefixSum(v) * 3 + (WaveActiveAnyTrue(v > 9) ? 1 : 0); }'''
COMPUTE = zlib.decompress(base64.b85decode(
    'c-n1M4NMbP9DnT{_YNr6V(UDhvMcoi!EFcP#1v+~go2GLG8HGwT5trjbt{xrS{B!q!WHeZLtTcjn4->*%sA&hoY5@BHjELbxGZKSgh0TKCCm}j'
    '#hHD*12n|=lK;p1-T(i8@80|U?~GM?19)PHkh}r`AdoFYVnR}dq#nsM5*!6omXxui5UgFuDXT2aBNy`p`|=ZWOXV)M8Ce!Qef)<;!jidmaUX(+'
    'k<dsIp2(3bssA(_UxJx*l_tfaPmlhij{MdAZ)Y%P^|{@9t{bb$%qH}*R<yzqw4g8-7M2P7MY!G&8B?L69SBSIGxPhABY{43r*050BV_rTkB9=2'
    ')d^%;CVsfatJo^mA4%4qmgOr7NqSpS{*IuDS1^W>;HMxhUq5A{_|B}DMOWbqO|;%Vgs&?hD(Hpx$Ow%KM*+3szLdbM;9`uOZ5NzpL1G^$Lvfg}'
    'zTc{6%%pHdpo0OR7}@+RQzEmk4L_Q7I)Kz<pqE!HGam{i2Tq%1Z>hm*poo)^u%uR!<-|?v2Izs2<7#q<FUi^(KQS@4c1E>o3*K#0St5sSw5O>%'
    'bCYO$C~ttp-${S|{i~V!x!w9#JANpAJ7almD6d>qn$a59M$G$IYDPxgWu<Sk$@duPeU`dsk<MADDJJQ@m5N)axd^;JPTl3HU&pE2TFS~(ceK)j'
    'Ucb(@W&;gfB<JpeoA|c9T?rnZ^U%=K2i@7QQP$>Rp)(u0$6GxP&TZnH4z7`btO*_n!!6o=rl=Go0lA_v!ZlgB7wb89J%;?0&n=XFgz_K_q^Lq;'
    '7&;kf=c$HAPV-~L3Wb0X;<qJXE-my}Vbcf^mqFJ8Xr+)|h>W90VTfYv<3gRq3iF8J#1gu-7vZvb?#}bkO)-zjNY5#?j~UBORe0xVCJgJ~BoIC7'
    'j|dON;>F$qUe$FRk36cq2VFNv7VbN<OOcjp=0k~VN(XR5`f65ek+fBi3AA=U?rrjk#T6$+VU0i+;6}XJf^0fw=1atK<3_qR*{Q+4$UWM#t;LBQ'
    'Z@47V^(Je2S~_!Ta+11p9(G^yx%0L;lWVu#lHu}z=r|+!fv_=a$kq!wT9Q=j%phWDw%cg+v+Lyn-z`S+V|&2zjGv~j-jWr`1CnlL)wTAvpn#Me'
    '`6Q+PE1x$TbTK68_~v}U#YF#~W?6e(luwBg{z$srV0%sb^-f#umv1`D)Va=6J<IT&gR|8$LsRje#zxQJMtOeGip%Vam-8>J^Hp$?>u*rch0dDK'
    '{r17xkiFb{Ocix@=JvFFb~Gcmr)QbvU6eaCIz2TP9{Xu@I(`PvSU3YSI)e?QR~eg7)+t2AK|^668q#~AyBRvW8YFQb{ar@g^HLim`pm2SE3fq`'
    '>)3?(u-1%Wta#8+9Kwo+n?p?w*g`_YN{0h_9GI(_b1+=ma4I#!QxifjNGE5hSqrs67F#){QvRY^dDWI#$98D0v}#5So4>+}uCx{fFwO9+!exam'
    '^>9-?*NC*2bMTzQ3SHUI^&kP2J>cbDC%FciYwSXe;#+@bmbx=e-H%W+ELJnvtDNdp4$tdRn{r5{jQLg$*@&CGVe_D2bJx87Hd=VhP#DBC$D%Kw'
    'MgR6|e#SKCqmq~kzURO^*__MErQI-455|cp1~n=1rwsKhHNi{&ut@Kr^J+kZ6FBG6rhNQI(LwF<gw&5H_Q9aNN4K&1ySooWI~B&*_U%T5?DZ80'
    'h~5a~sp22c%bsC`lz*FyI2&yJaP*s$s_1Rahwq4%_a@4Bq)tz&FWT`Nj=!!=?$vIsPq|s5u!(OjPEV&+Fe@ISni-%Um;@5r&?eRj-#%QoUT7Nh'
    'ivk68p!{4DmXsGB#mZj_OUh5iu<|^wIWYu)nn(nG>-fIImYpL(o!HCJh3V?5T?I8(z>q}j`)V~oq5yV(NM=2iC}L~80uJc{Uqgsy0O{{n5g$01'
    '<pn$XK{TaJO{fV1#fN#HyqY~31SOJmfcJwOtZz?@8N4u~TWrw(0ffycJO'))

