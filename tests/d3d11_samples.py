"""Two small programs made for the tests, as fxc compiles them to DXBC, whose registers hold more than one value: a hull and a geometry program.
Their values: float2 uv : TEXCOORD0 and float2 w : TEXCOORD1, float3 n : NORMAL and float f : TEXCOORD2, uint k : TEXCOORD3 and int m : TEXCOORD4."""
import base64
import zlib

HULL = zlib.decompress(base64.b85decode(
    'c-oCq-D(q25T3J}Zhq)b8har@OS%^#^+s|bQn03JlUk@r=!Q}esZxur7p*2ffc60-;BUODH-aeWg%6;`n?eO2!7Cr2PvA^<W_NmYsSAfQGv_<s%r|FtZlyZAzqa*lF?Duy;Qg(Q&Fynf3;=vd1Eg@j'
    'h%1AEU${Ox01Lr<<0r<_6vy=$;?L!MWCY-=6(>&D4dcd&4-NwCTX=_Zq(i)8#WR^OF8PdbnJ}K>xFdI{?nb+|)R<Xp*Mgwc44_?GnQb<g=AhABx<0cA&HvE_3AzRobh!z-'
    'G6}lU3A%<8bPb)Xt2G<Ue@Cpxx?VHKkj{hr?{FWm^m^G4Zxr4ryl3eZyrb|A<3BNWnB$@=SYB<fcf0jFYmc@&arGEp*y?WHT~~)6f@`%EDzb&QE12*hQan2i<~gnxc`z?CU|ykpANL#BuKLqbR9^?N'
    't5nWy1GuLS^QA~9`DOME`+Jt(Vc%hY$MOs8yX^bQU&rmRlt0Qvb{TEM_MWmkXgh50D7%2R@c3+RU~0N|iE=~8ZBQHfX~|U|--'
    'R5X(RT))$Y($IxD?IOxQZ7QSA#|de~Q1(DxogQC0c$LcjI$hmvQ_>n^OV(U8UuX#kKK&lNHUx|Ks4`%2Yn)<T|s`3&PO7oWe*=(#Lus&O!cpJd^$v^YIz^(@59F)ki45p#u-'
    'XS*i9Wj?F@WeOmX(=YEeWpRfhxQ~p!x-EOLTuJw*N%!`<;uljwYwfFW|&CB@9+HXUBtg3s|>q&Kwc*;l>-BWWgX>nmqUZK>B?n+#GCEBQ#u?WxoRlI`Ny^~(*-'
    'pYK74zVW@V?cT^5$VvpzQwy^@m3YD*i(wPn7}JMj;fFUJ5OxlasHvzS92mY7&QYIs9(}suEh=iowQ(c>Mh^&`_sh#2N-&psQ'))
GEOMETRY = zlib.decompress(base64.b85decode(
    'c-nnbPiqrV5TCcNY2q5&?OLUTQbGigQb7WW6sa~%69bwJO$jNeg+kE?9t_%>5b^=^D+q#@T>Jo@dh$?FLD7SF6c3(y@Tku0o7sKcEM0ia%x`{g{=D~QtKG`lhx&K@`OC0-'
    'ap$k9{CNCK0YE+rpiwU2nn&O_u134w{DpRo*E?KD3qQ?rI%{ySaEhn3!Bqm!=K($?_zuP8I8Fl3<qR(Ql*Cd7pJ3dPJ*a$REX(|V_z{0|y}K3!8&zlq8@E?)LA$fv>h~V?p7i#18&wzu?fPYkIm!Lf'
    '_a>1y?3v};w7&DPZ>)D6`;vXCsn|ExtK}Q(_Y{PE1ntIVBWT7wjz**Q&GqhF2B3xP8U}lq1GR-AYR`*NZm|`|7MtRq!L^O{p;wG*BD>7CVtYSf_t|#X9wuy`ZOwM+sO`|9KR`+K+?@mUB6Q7!`R`l+'
    'b)RY~deIr}qQ8u`==+xLqwZL`X1&DvJ<LP*J&)J!gNf-5iqRQg0mzgXS2xTVTtc;l&#S_C!Sb7Xnb3=jb#Q-@SH=`W){!?@mHWp1?+*@EOrF7Y%1t$?l-wo8UCXaIcY(2U04Ibexm`;V-'
    'lV7g5y0lz@vdTwKA1Cn?V7zc|7FB;4968t%`wu!{qEOS*JN?uCnFxlkQ(UwGtIGiKgP@*g1MtkhWGG0ReXlx7aYRbW$u*m3D4dyz1Te9e1h40eM~(h{giqLpE;%;n|C^;o@Cu5XZf6L-'
    'U8NDkvqe=alQC%$bTMxJ9NK8xnD0ncg?oVr#C0FCFg)xR_5zxA?7Rg$-GU@#<9gG^SA6BeKX<P<{4aMJe)PgmKl3$&He(#OL_Ms&!X5%a7!ukDcluY{{dMDi^%'))
