"""Two compute programs made for the tests, as glslang compiles them to SPIR-V, and the first as spirv-opt then rewrites it
(which is what Unity stores for `#pragma use_dxc vulkan`: values handed from block to block, not variables)."""
import base64
import zlib

HEAD = '''#version 450
layout(local_size_x = 1) in;
layout(std140, set = 0, binding = 2) uniform Look { vec4 _Tone; ivec4 _Steps; };
struct In_type { uint[16] value; };
layout(std430, set = 0, binding = 0) readonly buffer In { In_type In_buf[]; };
struct Out_type { uint[16] value; };
layout(std430, set = 0, binding = 1) buffer Out { Out_type Out_buf[]; };
'''
TURNS_SOURCE = HEAD + '''uint a; uint b; uint i; uint x; uint y; uint t;
void main()
{
    a = 0u;
    b = 1u;
    for(i = 0u ; i<8u ; i++)
    {
        if((i & 3u)==2u){continue;}
        a = a + i;
    }
    for(i = 0u ; i<9u ; i++)
    {
        switch(int(i & 3u)){
            case 0:
                if(a==20u){continue;}
                break;
            case 1:
                b = b * 3u;
                break;
            default:
                if(b>500u){break;}
                b = b + i;
                break;
        }
        a = a ^ b;
    }
    x = In_buf[0].value[0];
    y = In_buf[0].value[1];
    while(true){
        if(y==0u){break;}
        t = x % y;
        x = y;
        y = t;
    }
    i = 0u;
    while(true){
        i = i + 1u;
        t = i * x;
        if(t>30u){break;}
        if((t & 1u)==0u){continue;}
        b = b + t;
        if(i==9u){break;}
    }
    Out_buf[0].value[0] = a;
    Out_buf[0].value[1] = b;
    Out_buf[0].value[2] = x;
    Out_buf[0].value[3] = i;
    Out_buf[0].value[4] = t;
}
'''
VALUES_SOURCE = HEAD + '''vec4 u_xlat0; vec2 u_xlat1; mediump vec4 u_xlat16_2; ivec2 u_xlati3;
void main()
{
    const vec4 ImmCB_0[2] = vec4[2](vec4(1.0, 0.0, 0.5, 2.0), vec4(3.0, 4.0, 5.0, 6.0));
    float TempArray0[3] = float[3](1.0, 2.0, 3.0);
    u_xlat0 = uintBitsToFloat(uvec4(In_buf[0].value[0], In_buf[0].value[1], In_buf[0].value[2], In_buf[0].value[3]));
    u_xlati3.x = findMSB(int(In_buf[0].value[4]));
    u_xlat16_2 = _Tone * _Tone;
    u_xlat1 = mod(u_xlat0.xy, _Tone.xy);
    u_xlat0.x = ImmCB_0[In_buf[0].value[5] & 1u].y;
    u_xlat0.y = sign(_Tone.y);
    u_xlat0.z = u_xlat16_2.x * 1.3;
    TempArray0[In_buf[0].value[6] % 3u] = u_xlat1.x;
    Out_buf[0].value[0] = floatBitsToUint(u_xlat0.x);
    Out_buf[0].value[1] = floatBitsToUint(u_xlat0.y);
    Out_buf[0].value[2] = floatBitsToUint(u_xlat0.z);
    Out_buf[0].value[3] = floatBitsToUint(u_xlat0.w);
    Out_buf[0].value[4] = floatBitsToUint(u_xlat16_2.y);
    Out_buf[0].value[5] = (findMSB(int(In_buf[0].value[4]))<u_xlati3.x) ? 1u : 0u;
    Out_buf[0].value[6] = floatBitsToUint(u_xlat1.y + TempArray0[In_buf[0].value[7] % 3u]);
}
'''
TURNS = zlib.decompress(base64.b85decode(
    'c-n22`%~6M6vp?xh$tqQ2$`e^DiB5}qRePsnAB1<m9(-HC}q?HK}j>2QbtW3yr*fJWunbA{m@@g|4`F)n(3T<KPS&@FU+!gF3&m7o;|x?a@qRHA!I^XC=K6-'
    '!q1G56-'
    '^LbNt`!!b$7KK8`;;gti4t3(?c%$sjWOrlHU;WG6wn%4ywLFaQPUg;A3N>Xt&8+g8yrR+)mDVX7$;D&)O*GLbuGh=%0^k{do?2_y6#@uoJt+()D~7Tje?@k0'
    '*RC7vXay;dAvrK9k})^}kNejFWxNZ)0skm`%J1nX|;3NaC3;gRX)YPsovVvgMd5+HADvB2Qh<5+B_|Ek3m(Pi9{_Rw9=oH{(AAf3r_b>}7B>`?SP9lbDslqS'
    'EQBsiDcU9nU&=X0X?>_l)yzhMURlF~?JRjf`J2PkC)kc)dX_Yg|vNZmzJ>o>binvesVQj$V6h2eo?>zTNCy<(=q^^DbBGx3KwI??!Ht*vkEVXFHJaJsCL^_>'
    'L!hwP(lStG#*|z4qo6@?RtWRdT3&J>h#hk?*=QQu#jjq+0%d0|&J)mX*rZ*EXue`jE3!%y%+BbTJ;$v-!w3ANyQ=9>MuBd?w(m@)LB+<z8gL26+4-'
    '8hwjai&RQ~=z1!AbUh9IpW^!r7@dEUNagfIz&-=J&aZF|&(h;RNv6u!uLYg<`CsBQE545*#!~Ebhphtpi(pH5qpG+IKM?PE^m-'
    'qD7rr&{(b#I66MLW#dk#D+kZWA7x!gOG=aKs~xoh#6=jv6P#H(=l`3Zgjx_VdF1xa1Yi`0A}wuRKZLFPtR^Cs*~F87N`%@?C<rY<TklF<Nmk;A@})Vu|q)_j'
    'z{ei^;iyA3XX%Pmy>Qsh?NpC#m2>T;~+UHlP#YtgMCW~VztwXKuUNt|`;yA8S1#eJ2yCa+J<U;{quU7v4A;<Y;bGJ3*#Z8^Gjcy>6RYFi<rgE%XQ+lbte<XP'
    'hKtc3Sjc&<WM?Rc(A@NEwNdeXa_i1#z`HsiC&_3q|`U!%i!C3V|^&iC$?q(2+tIhDqD`)%I#UCFTc@8F}cwjvw$-6Gg}hkXwp#qLH{9(&-'
    'ihkMc^bFaH6ec1arFa37xmC=KKugmcP-'
    'x@pjedwle?)~oE)wW+oKXLYx&*JvGxCi;JntX^n7pe1y_#9$?2hf@SVf?Lbhn;PJZ=ls>03N;Y=uPU>Q{=4~#5PC`hh!dhH9U&_sH@=-'
    '8AIrgI6lXc9vVUCzbhlo|0DcOK2ELdPMpB!xU0<x=l?PLw>RYzbSF8pQFmr)I~Cuv0`F7o&-'
    'O9u;(kh8dk;TDSLXWTG<xfgF_%kiXJm{K`wY2;k;h!Fv&s8)j@(wm^Z1-'
    '|@4|WK|2Z`@UKh|c!|Rgcbs_d$h&ttQF{#0&gy(S5BSS9l4c;HS!#DX~DZT&7`6m8`{enFk_Er(By*sz?H|&@6h+*#(!QKXY2Y<tUMXd~buL$-'
    'o*n9XJ_G`|?un&r0?}L4S|3C6I?2z#<F<c-!'))
TURNS_OPTIMIZED = zlib.decompress(base64.b85decode(
    'c-n21+e_6!5XV=KnsF!#4KpjslNuOioy-GWygX!3(Z#Z&3kDTLWJ*GmLMag`mPHhbVm+Eg_)_%Jn`M7c_XwKV^Vu4<b7I|{neTk(w)-'
    'oQpIYQxo=du7_sL~{%U!-`oal=D-oC$MfBm(-^Yz;r8`QqkB|J`TC9Y8ZIaeU-'
    '%DGG3s$V941)e9139DVShh#4TzgIjD6EnrGm?L0Xyqs_yvL`&gz@PQE6910>{1fgNcIDFZdc&=9m61oIeD3GS=RuUu*x!5#{W-'
    '=zB4(bEZOrGsx6W0_DwSU6dwjxk>Uo7=G~POV>W~*la*`N9E|pa*t4vtRjJ}+FgIr<aR1qieR8foNts{1j8-'
    '0v_a<i<@dH>{t{th^|+RR&ZYb6Vvx9Zl&S?7Ehz0UE7&!xZ}B|p{eKt6^p<k(3s6n`9Bk;&<X=gsCY8s(rf9wi5z?S1q*%Li~igma7>RDKlY@HCPqOrKSr;$'
    'D@@-)H2Y_Dyn9IoyM=w#$9W$H#&FE*gDbKV)Bmtos+Y$n(8rHj4R3--B(&*fwCB6RFJ4K5N%I^Hn02VAtPIkyrS4?z~=O>UlwYi+Ecz+^bpmR-xCs^-'
    'VHgZMf7{>1UDUs-&J}$f~~$_d05ti7>XVk6<dnTmKFCrlOveAXg(-'
    '8@@O2mG~N++h}Za%tmeVk?jTjRoek<p}(83*U{fv?4c)WuaQ+tJ~gJl_4sOk2e?a{(Q9wh@cfcIRKFFufp@zFPTlXoxszJT=|dV!gPGxWdeKOnjLBDRO|mlh'
    'HNmqHITP_}POso?A$BvoZH8BEt+LwiYmIo?%xw3-'
    '^CH5e{Y;V`^PXC_fX%SC;@{@)PnK^V^}dg4u`^x((*!<kZ1Zq8!I3t(9w5(Dbnj|?F2(+vb%O6&XS8<l4Lb=Y;7{eirwsly7>##^cxOz$FX629Gk31b*k<up'
    '+huHeZ!d6m@ScVDthqPm@n6h*FPizPO*t;&cLAPmWYrJTv&-Z-3#JQ9S5#BC$@?`kP~H!+dX4QBIjOA=o7U9BIn;C&-'
    'm7MQefTHM8@i7ErMcTT(chr<0aLr$`u!Wu^7j+32YJA}`CITLO<!-L4}Bdn+-'
    'e(?H3Zin+`Y&{rk1<(>AK;*M=f=5j~MQIekRWAlxsN3dnAfwd;Wn~gTx()=G|kk@4)th9X5CUG5_DjZ)3OQ`j|HvuupPeQ(&JECt$~OV4s2=XSM-'
    '5nFBikc9Q-D>~s$76xeBc|69J!8Cib-cDfTt'))
VALUES = zlib.decompress(base64.b85decode(
    'c-n=P?N?M)6vpqoFbpa-zA=Q82t;qvWFbfzGLssF6s8nrFJ=)6g{hF0k*TGrg}qspS!y3ztB?H$ed}N9OKY|FxxYPYuj#JUurBxP=REt_`|NYhzL|7aV-'
    '%&L<xxKRHHv?$qO>59V7c%f9@{@wo?n<MZ|U2t^DCoF;OX35QG@(NQC6P0!!ySeFNj|@=)@d*h6P<K?;QLQ@mxpDF5b#%fl~=~CMwE16ZqLM)?X|B#sBzcqP'
    'v+_Egg3_ZM8ccx8IEi<ef%$pibAY6j%YhZRn?+?e(YK_^8X{L|q+DCe&fRt_};eIy8iFJ^vKBq@3+@x#YNa!v02~9&04~bnwjteI2*RNMmo5XPxjH8S8HocA'
    'k7nVmFa%KJc>9GI=Yf3BJy)2;OIh%x;e5DrT>Y%}S40P2p_CKF!P(g;#KO(>SZJ72l4%8qD%s!+eSJXV?bGUeBLm_sF;<tTo1qp$2h`R%%itMk{qoQ=2wwlO'
    'm?t>#3Fcm*6(K`Sv<~Cmgf8sjaU00erLAo8;XFU-f%x>y7hM`(alD<(Bccn)JH-'
    'w!m$3HS7n|cw3pvhT3GqJ<xh?#s6_~8NgrdZ7#p<j0@;h(YE;~v8(v2y|Zo)N8#%p?m=tRovkr<Hr0M6Hivq|Te;72md2QCcHHs!T-MIv-'
    'eBLZ+0O<0&x&d7<2;VT)%hN|lbY9lV(oLapOB})t!0wE*R{XM-tNJE2|I`VDr2)>qYgQj{}Fknr+*u=c(crx=rjJjYo9s6dDs4O5?uSqJTcxS#sd4H_9?Kn^'
    '8ahMw(IEYzTRe>3H8VY`wr{1r(Y_O<}5{U{}!ZySj*^3jo4bBgV;NSy_~*Kl}=L%>xl2-'
    '`nqS3T5o`3{EZ3xcE|64WBjfJey8K#3&;5PCGfi)|9&`o#nOBIAUSrRrSpsQxrdn7b+5*@IFBU6DZ4nE;ViOGkAkg`eNp={&fq9>RoMaU1AX+4UgGw_)p@<g'
    'PjI)b#)a^XapUYr;0%FZ5Ke(_+F%Wjzrz*B-$frEm(^%r*bTOebCYuMo=S)}3~v4-V8hOTN&I#0Y4k_PWha=``uT)fPq<pY0Ov2!Q~LneBzgzw3stGT-tU(='
    '(+A)Ta*tnOPS>UP{tz{=y*LC%b+iv0cI);!uQR86t@azN*XB%r3Vq9S3a-t+$#<aFX-|XeKB|2b?1=N5L3b408F*IDw-'
    'V|(>+1P7oXga64lM6t9OE0|b9)C|Ia=rA^pZL9I1a}&-'
    'gEUejrYM9$>jqu%l$OHu)g1@{%QE8|Dmg|=`Vtt{zqV@e<ne{9sM)#P5)z8XVX6mZu;lIO#gg>ekc0p;hX*^=;xjOr{Jc40nGF-Cg^vge-'
    'Xavf5!Rp^|=IY`j^2>|4M>>8T~8pjr;lk^vEyZSdUx+vmSZX^~fdHBfoS#auDCI!2b}AejmTVU-92XPvd<HK8dg8c`ad06RhbPepa*ZIQPD0--'
    'Dap4+-nO?$-Sy9J^mP!1C_y{KVb4;o{r`KgZqwnb<eoe*FS&x!g)v+bnCl1^*wZ@_;=50?7r^A^'))
