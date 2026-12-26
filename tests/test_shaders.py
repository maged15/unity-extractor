"""Checks of the shader rebuild on programs made up on the spot: python -m unittest discover tests"""
import base64, collections, re, struct, sys, tempfile, types, unittest, zlib
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / 'shader_rebuild'), str(ROOT / 'tests')]
import bits, cross, d3d11_samples, dxil, dxil_samples, naming, plan, rebuild, rebuild_compute, shaderlab, smolv, spirv, spirv_samples, unity_shader as us  # noqa: E401,E402
import gl_depth

GLSL = '''#ifdef VERTEX
#version 310 es
uniform mediump vec4 _Tint;
in highp vec4 in_POSITION0;
out mediump vec4 vs_COLOR0;
void main()
{
    vs_COLOR0 = _Tint;
    gl_Position = in_POSITION0;
    return;
}
#endif
#ifdef FRAGMENT
#version 310 es
uniform mediump float _Count;
uniform lowp sampler2D _MainTex;
in mediump vec4 vs_COLOR0;
layout(location = 0) out mediump vec4 SV_Target0;
mediump vec3 u_xlat16_0;
mediump int u_xlati16_1;
highp float u_xlat2;
void main()
{
    u_xlat16_0.xyz = texture(_MainTex, vs_COLOR0.xy).xyz * vec3(_Count) + vec3(0.25, 0.5, 1.0);
    u_xlati16_1 = int(u_xlat16_0.x);
    u_xlat2 = vs_COLOR0.x * 0.1;
    SV_Target0 = vec4(u_xlat16_0.xyz, u_xlat2);
    return;
}
#endif
'''

METAL = '''#include <metal_stdlib>
using namespace metal;
struct Mtl_FragmentIn
{
    ushort TEXCOORD0 [[ user(TEXCOORD0) ]] [[ flat ]];
    half3 COLOR0 [[ user(COLOR0) ]] ;
};
struct Mtl_FragmentOut
{
    half4 SV_Target0 [[ color(0) ]];
};
fragment Mtl_FragmentOut xlatMtlMain(
    Mtl_FragmentIn input [[ stage_in ]])
{
    Mtl_FragmentOut output;
    short u_xlati16_0;
    bool u_xlatb1;
    u_xlati16_0 = short(int(input.TEXCOORD0) + 2);
    u_xlatb1 = 0x3<int(u_xlati16_0);
    output.SV_Target0.xyz = input.COLOR0.xyz + float3(0.25, 0.25, 0.25);
    output.SV_Target0.w = half(float(u_xlatb1));
    return output;
}
'''


def container(*names):
    """A DXBC container with empty chunks of these names."""
    offsets = [32 + 4 * len(names) + 8 * i for i in range(len(names))]
    body = struct.pack(f'<{len(names)}I', *offsets) + b''.join(n + struct.pack('<I', 0) for n in names)
    return b'DXBC' + bytes(16) + struct.pack('<III', 1, 32 + len(body), len(names)) + body


class Direct3D12(unittest.TestCase):
    def test_dxil_is_named_and_plain_bytecode_is_not(self):
        plain = container(b'ISGN', b'SHEX')
        self.assertEqual(us._program_dxbc(b'head' + plain + b'tail'), plain)
        with self.assertRaisesRegex(rebuild.RebuildError, 'DXIL'):
            rebuild.decompile(us._program_dxbc(b'head' + container(b'ISG1', b'DXIL')), 'unused')
        self.assertEqual([dxil.is_dxil(x) for x in (plain, container(b'ISG1', b'DXIL'), dxil_samples.PIXEL)], [False, True, True])

    @unittest.skipUnless(dxil.library_path(), 'needs dxil-spirv')
    def test_a_pixel_program_comes_back_with_names_and_exact_constants(self):
        tones = constants(112, _Before=(0, 2), _Tones=(32, 4), _After=(96, 0, 1))
        program = dxil.Dxil(dxil_samples.PIXEL, us.Parameters(buffers={'Look': tones}, bindings={'Look': 0}, textures={'_MainTex': {'index': 0, 'sampler': 0, 'dim': 2, 'multisampled': False}}))
        text = program.finish()
        for part in ('_MainTex.Sample(sampler_MainTex, ', '_Tones[n', 'QuadReadAcrossX(in_TEXCOORD0.x)', ': SV_IsFrontFace;', '_Look_at((0u - n', ' + 1).x'):      # `_Tones[i - 1]` is compiled as a register of `_Before`
            self.assertIn(part, text)
        self.assertNotIn('_Before[n', text)
        self.assertEqual(program.needs, {'quadshuffle'})

    @unittest.skipUnless(dxil.library_path(), 'needs dxil-spirv')
    def test_a_hull_program_keeps_settings_the_library_drops(self):
        hull = dxil.Dxil(dxil_samples.HULL, us.Parameters())
        self.assertEqual((hull.tess, hull.points), ({'shape': 'triangles', 'spacing': 'pow2', 'winding': 'cw', 'most': '16.0'}, 3))

    @unittest.skipUnless(dxil.library_path(), 'needs dxil-spirv')
    def test_a_compute_program_with_wave_operations(self):
        program = dxil.Dxil(dxil_samples.COMPUTE, us.Parameters(buffers_srv={'_In': 0}, uavs={'_Out': 0}))
        text = program.finish()
        for part in ('RWStructuredBuffer<u0_item> _Out', 'WaveActiveSum(', 'WavePrefixSum(', 'WaveActiveAnyTrue(', '[numthreads(64, 1, 1)]'):
            self.assertIn(part, text)
        self.assertEqual(program.needs, {'wavemath', 'wavevote'})


def constants(size, **fields):
    """Unity's record of a constant buffer named Look: {field: (offset, elements, components, columns of a matrix)}."""
    params = {}
    for name, (offset, count, *more) in fields.items():
        columns = more[1] if len(more) > 1 else 0
        params[name] = us.Param(name, offset, 'float', more[0] if columns else 1, columns or (more[0] if more else 4), count, bool(columns))
    return us.ConstantBuffer('Look', size, params)


class ComputedConstants(unittest.TestCase):
    """Which field a constant at a computed place belongs to: the number beside the index does not prove it."""
    def read(self, look, *reads):
        body = f'cbuffer cb0_buffer : register(b0)\n{{\n    float4 cb0[{look.size // 16}];\n}};\n' + ''.join(f'x = {r};\n' for r in reads)
        text, _ = naming.name_program(body, us.Parameters(buffers={'Look': look}, bindings={'Look': 0}))
        return [line[4:-1].strip('()') for line in text.splitlines() if line.startswith('x = ')], text

    def test_only_a_certain_field_is_named(self):
        look = constants(176, _A=(0, 4), _One=(64, 0), _B=(80, 4), _Last=(144, 0))
        got, text = self.read(look, 'cb0[i].x', 'cb0[i + 5].x', 'cb0[i + 7].x', 'cb0[i + 4].x', 'cb0[i + 3].x', 'cb0[(0u - i) + 3].x', 'cb0[(0u - i) + 8].x')
        self.assertEqual(got, ['_A[i].x', '_B[i].x', '_B[i + 2].x', '_Look_at(i + 4).x', '_Look_at(i + 3).x', '_A[(0u - i) + 3].x', '_Look_at((0u - i) + 8).x'])
        self.assertIn('if (i == 4u) return _One.xyzw;', text)

    def test_a_matrix_is_not_taken_for_the_array_behind_it(self):
        look = constants(128, _M=(0, 0, 4, 4), _A=(64, 4))
        got, text = self.read(look, 'cb0[i + 3].y')
        self.assertEqual(got, ['_Look_at(i + 3).y'])
        self.assertIn('return float4(_M._m03, _M._m13, _M._m23, _M._m33);', text)

    def test_what_shares_the_last_register_of_an_array_is_read_too(self):
        look = constants(48, _A=(0, 2, 1), _Packed=(20, 0, 2), _B=(32, 1, 4))
        _, text = self.read(look, 'cb0[i + 1].y')
        self.assertIn('if (i == 1u) return float4(_A[1], _Packed.x, _Packed.y, ', text)

    def test_an_array_of_matrices_keeps_its_element(self):
        look = constants(192, _Ms=(0, 3, 4, 4))
        got, _ = self.read(look, 'cb0[(i * 4) + 2].xyz', 'cb0[(i * 4) + 5].x')
        self.assertEqual(got, ['_Ms[i]._m02_m12_m22', '_Ms[i + 1]._m01'])

    def test_an_element_is_named_only_when_all_of_its_index_is_scaled(self):
        look = constants(192, _Ms=(0, 3, 4, 4))
        self.assertEqual(self.read(look, 'cb0[(k + i * 4) + 2].x')[0], ['_Look_at((k + i * 4) + 2).x'])
        self.assertEqual(self.read(look, 'cb0[((k + i) * 4) + 2].x')[0], ['_Ms[(k + i)]._m02'])
        for more, wanted in (('', '_Ms[i]._m02'), ('n = n + 1;', '_Look_at(n + 2).x'), ('n += 4;', '_Look_at(n + 2).x'), ('n++;', '_Look_at(n + 2).x'), ('if (n == 4) {}', '_Ms[i]._m02')):
            self.assertEqual(self.read(look, f'0;\nn = i * 4;\n{more}\nx = cb0[n + 2].x')[0][-1], wanted, more)

    def place(self, text, i, rows):
        """The value (its number in the buffer) that a read of _M or _A names, worked out for one index."""
        name, *at = re.findall(r'^\w+|\[[^\[\]]*\]', text)
        at = [eval(re.sub(r'(\d)u', r'\1', x[1:-1]).replace('/', '//'), {'i': i}) for x in at]
        for v, limit in zip(at, rows):
            self.assertLess(v, limit, text)
        return at

    def test_one_number_for_register_and_component(self):
        m, ms, a = constants(80, _M=(16, 0, 4, 4)), constants(160, _M=(16, 2, 4, 4)), constants(80, _M=(16, 4))
        for at in range(16):
            for i in range(16 - at if at % 4 == 0 else 0):
                got = self.read(m, f'cb0[(i + {at + 4}u) >> 2u].xyzw[i & 3u]')[0][0]
                row, column = self.place(got, i, (4, 4))
                self.assertEqual(column * 4 + row, at + i, got)
                got = self.read(a, f'cb0[(i + {at + 4}u) >> 2u].xyzw[i & 3u]')[0][0]
                element, lane = self.place(got, i, (4, 4))
                self.assertEqual(element * 4 + lane, at + i, got)
        for i in range(32):
            got = self.read(ms, 'cb0[(i + 4u) >> 2u].xyzw[i & 3u]')[0][0]
            element, row, column = self.place(got, i, (2, 4, 4))
            self.assertEqual(element * 16 + column * 4 + row, i, got)
        self.assertEqual(self.read(m, 'cb0[((i & 3u) + 4u) >> 2u].xyzw[(i & 3u) & 3u]')[0], ['_M[(i & 3u)][0]'])

    def test_what_stays_in_a_register(self):
        for text, small in (('i & 3u', 1), ('(i & 2)', 1), ('(a + b) % 4u', 1), ('a | b & 3u', 0), ('i & 7u', 0), ('i % 5u', 0), ('(a) + (b & 3u)', 0), ('i', 0), ('i % 4', 0)):
            self.assertEqual(naming._below_four(text), bool(small), text)


class Numbers(unittest.TestCase):
    def test_every_float_can_be_written(self):
        for number in (0x7f7fffff, 0x7f7ffffe, 0xff7fffff, 0xff7ffffe, 0x00000001, 0x80000001, 0x3f800001, 0):
            v = struct.unpack('<f', struct.pack('<I', number))[0]
            self.assertEqual(struct.pack('<f', float(shaderlab.num(v))), struct.pack('<f', v), hex(number))


class Gaps(unittest.TestCase):
    def test_every_compiler_is_told_the_places(self):
        text = rebuild.plain_buffers('cbuffer Look : register(b0)\n{\n    float4 A : packoffset(c0);\n    float4 B : packoffset(c2);\n};\n', True)
        self.assertIn('    float4 B AT(c2);', text)
        newer = text.split('#elif defined(UNITY_COMPILER_DXC)')[1].split('#else // OpenGL')[0]
        self.assertIn('#define AT(place) : packoffset(place)\n', newer)
        self.assertIn('#define AT(place)\n', text.split('#else // OpenGL')[1])                 # loose constants have no place


class InterfaceArrays(unittest.TestCase):
    def test_an_array_between_stages_is_taken_apart(self):
        ports = cross.spread([cross.Port('in_TEXCOORD2', 'TEXCOORD2', cross.T('float', 2, (3,)), 'centroid')])
        self.assertEqual([(p.name, p.semantic, p.t.dims, p.how) for p in ports], [(f'in_TEXCOORD2[{k}]', f'TEXCOORD{k + 2}', (), 'centroid') for k in range(3)])
        self.assertEqual([cross.of_point(n, 'id') for n in ('a', 'a[2]')], ['a[id]', 'a[id][2]'])


GEOMETRY = '''#ifdef VERTEX
#version 410
in vec4 in_POSITION0;
layout(location = 0) out vec4 vs_COLOR0;
void main()
{
    gl_Position = in_POSITION0;
    vs_COLOR0 = in_POSITION0;
    return;
}
#endif
#ifdef FRAGMENT
#version 410
layout(location = 0) in vec4 gs_COLOR0;
layout(location = 0) out vec4 SV_Target0;
void main()
{
    SV_Target0 = gs_COLOR0;
    return;
}
#endif
#ifdef GEOMETRY
#version 410
layout(location = 0) in vec4 vs_COLOR0 [1];
layout(invocations = 2) in;
layout(lines) in;
layout(line_strip) out;
layout(location = 0) out vec4 gs_COLOR0;
layout(max_vertices = 3) out;
void main()
{
    gl_Position = gl_in[1].gl_Position;
    gs_COLOR0 = vs_COLOR0[0];
    gl_PrimitiveID = gl_PrimitiveIDIn + gl_InvocationID;
    EmitVertex();
    EndPrimitive();
    return;
}
#endif
'''


class Geometry(unittest.TestCase):
    def test_glsl_becomes_a_stream_function_between_the_stages(self):
        stages = cross.opengl(GEOMETRY)
        shared = cross.links({k: [v] for k, v in stages.items()})
        v, g, f = (stages[s].finish(shared) for s in ('vertex', 'geometry', 'fragment'))
        for line in ('[instance(2)]', '[maxvertexcount(3)]', 'line StageIn i[2]', 'inout LineStream<StageOut> gs_stream', 'uint gl_PrimitiveIDIn_in : SV_PrimitiveID',
                     'uint gl_InvocationID_in : SV_GSInstanceID', 'gs_stream.Append(gl_vertex());', 'gs_stream.RestartStrip();', 'vs_COLOR0[k] = i[k].m0;', 'gl_in_Position[k] = i[k].m1;'):
            self.assertIn(line, g)
        # both sides of each join declare the same list, positions included for the program that reads them
        member = 'float4 m1 : SV_Position;'
        self.assertIn(member, v)
        self.assertIn(member, g)
        self.assertIn('float4 m0 : COLOR0;', f)


def assembled(*instructions):
    """A SPIR-V module of (opcode, operands...) words."""
    words = [0x07230203, 0x10000, 0, 100, 0]
    for op, *operands in instructions:
        words += [(len(operands) + 1) << 16 | op, *operands]
    return words


def string(text):
    raw = text.encode() + bytes(4 - len(text) % 4)
    return struct.unpack(f'<{len(raw) // 4}I', raw)


class VulkanGeometry(unittest.TestCase):
    def test_the_flip_around_each_vertex_goes_and_the_layout_is_kept(self):
        # one point in, two strips' worth of calls; gl_Position.y is turned before EmitVertex and back after it
        module = assembled(
            (15, 3, 1, *string('main'), 10, 11), (16, 1, 19), (16, 1, 29), (16, 1, 26, 3), (16, 1, 0, 2),
            (72, 20, 0, 11, 0), (71, 20, 2),
            (19, 2), (33, 3, 2), (22, 4, 32), (23, 5, 4, 4), (21, 6, 32, 1), (43, 6, 7, 1), (43, 6, 8, 0),
            (30, 20, 5), (28, 21, 20, 7), (32, 22, 1, 21), (32, 23, 3, 20), (32, 24, 1, 5), (32, 25, 3, 5), (32, 26, 3, 4),
            (59, 22, 10, 1), (59, 23, 11, 3),
            (54, 2, 1, 0, 3), (248, 30),
            (65, 24, 31, 10, 8, 8), (61, 5, 32, 31), (65, 25, 33, 11, 8), (62, 33, 32),
            (65, 26, 34, 11, 8, 7), (61, 4, 35, 34), (127, 4, 36, 35), (62, 34, 36), (218,),
            (61, 4, 37, 34), (127, 4, 38, 37), (62, 34, 38), (219,),
            (253,), (56,))
        program = spirv.Vulkan(module, types.SimpleNamespace())
        text = program.finish()
        for line in ('[instance(2)]', '[maxvertexcount(3)]', 'point StageIn i[1]', 'inout TriangleStream<StageOut> gs_stream', 'gs_stream.Append(gl_vertex());', 'gs_stream.RestartStrip();'):
            self.assertIn(line, text)
        self.assertNotIn('gl_Position.y = -', text)


TESSELLATION = '''#ifdef VERTEX
#version 410
in vec4 in_POSITION0;
layout(location = 0) out vec4 vs_TEXCOORD0;
void main()
{
    vs_TEXCOORD0 = in_POSITION0;
    return;
}
#endif
#ifdef HULL
#version 410
layout(vertices=3) out;
layout(location = 0) in vec4 vs_TEXCOORD0[];
layout(location = 0) out vec4 hs_TEXCOORD0[];
patch out vec3 hs_patchTEXCOORD3;
void control_point()
{
    hs_TEXCOORD0[gl_InvocationID] = vs_TEXCOORD0[gl_InvocationID];
}
void fork_phase1()
{
    gl_TessLevelOuter[0] = vs_TEXCOORD0[0].x;
    hs_patchTEXCOORD3 = vs_TEXCOORD0[1].xyz;
}
void main()
{
    control_point();
    barrier();
    if (gl_InvocationID == 0) {
        fork_phase1();
    }
}
#endif
#ifdef DOMAIN
#version 410
layout(triangles) in;
layout(fractional_even_spacing) in;
layout(cw) in;
layout(location = 0) in vec4 hs_TEXCOORD0[];
patch in vec3 hs_patchTEXCOORD3;
void main()
{
    gl_Position = hs_TEXCOORD0[0] * gl_TessCoord.x + vec4(hs_patchTEXCOORD3, 0.0);
    return;
}
#endif
'''

BIAS = '''#ifdef VERTEX
#version 410
uniform vec4 unity_LightShadowBias;
uniform vec4 unity_FogParams;
in vec4 in_POSITION0;
layout(location = 0) out float vs_TEXCOORD1;
layout(location = 1) out float vs_TEXCOORD2;
vec4 u_xlat0;
float u_xlat1;
float u_xlat2;
void main()
{
    u_xlat0 = in_POSITION0;
    u_xlat1 = unity_LightShadowBias.x / u_xlat0.w;
    u_xlat1 = clamp(u_xlat1, 0.0, 1.0);
    u_xlat2 = u_xlat0.z + u_xlat1;
    u_xlat1 = max((-u_xlat0.w), u_xlat2);
    gl_Position = u_xlat0;
    vs_TEXCOORD1 = u_xlat0.z;
    vs_TEXCOORD2 = u_xlat0.z;
    return;
}
#endif
#ifdef FRAGMENT
#version 410
uniform vec4 unity_FogParams;
uniform sampler2D _CameraDepthTexture;
layout(location = 0) in float vs_TEXCOORD1;
layout(location = 1) in float vs_TEXCOORD2;
layout(location = 0) out vec4 SV_Target0;
vec4 u_xlat0;
bool u_xlatb0;
void main()
{
    u_xlat0 = texture(_CameraDepthTexture, vec2(vs_TEXCOORD2, 0.0));
    u_xlatb0 = u_xlat0.x==1.0;
    SV_Target0 = vec4(vs_TEXCOORD1 * unity_FogParams.z + unity_FogParams.w);
    return;
}
#endif
'''


class Tessellation(unittest.TestCase):
    def test_hull_is_cut_at_its_barrier_and_takes_the_layout_of_the_domain(self):
        stages = cross.opengl(TESSELLATION)
        shared = cross.links({k: [v] for k, v in stages.items()})
        hull, domain = (stages[s].finish(shared) for s in ('hull', 'domain'))
        for line in ('[domain("tri")]', '[partitioning("fractional_even")]', '[outputtopology("triangle_ccw")]', '[outputcontrolpoints(3)]',
                     '[patchconstantfunc("patch_constants")]', 'InputPatch<StageIn, 3> patch', 'uint id : SV_OutputControlPointID', 'void gl_patch()', 'o.c0 = hs_patchTEXCOORD3;'):
            self.assertIn(line, hull)
        self.assertNotIn('barrier', hull)
        for line in ('[domain("tri")]', 'const OutputPatch<StageIn, 3> patch', 'float3 location : SV_DomainLocation', 'hs_patchTEXCOORD3 = f.c0;'):
            self.assertIn(line, domain)

    def test_a_cut_at_a_barrier_keeps_the_local_variables_on_both_sides(self):
        body = 'void gl_main()\n{\n\tint i1;\n\ti1 = 0;\n\tbarrier();\n\tif (gl_InvocationID == 0)\n\t{\n\t\ti1 = 1;\n\t}\n}'
        self.assertEqual(cross.split_at_barrier(body), 'void gl_main()\n{\n\tint i1;\n\ti1 = 0;\n}\nvoid gl_patch()\n{\n\tint i1;\n\t\ti1 = 1;\n}')


class OlderState(unittest.TestCase):
    def test_a_pass_state_without_the_conservative_field_is_read(self):
        num = lambda v: {'val': v, 'name': '<noninit>'}
        blend = {k: num(v) for k, v in (('srcBlend', 1), ('destBlend', 0), ('srcBlendAlpha', 1), ('destBlendAlpha', 0), ('blendOp', 0), ('blendOpAlpha', 0), ('colMask', 15))}
        stencil = {k: num(v) for k, v in (('pass', 0), ('fail', 0), ('zFail', 0), ('comp', 8))}
        state = {'rtSeparateBlend': False, 'rtBlend0': blend, 'zClip': num(1), 'zTest': num(4), 'zWrite': num(1), 'culling': num(2), 'offsetFactor': num(0), 'offsetUnits': num(0),
                 'alphaToMask': num(0), 'stencilOp': stencil, 'stencilOpFront': stencil, 'stencilOpBack': stencil, 'stencilRef': num(0), 'stencilReadMask': num(255),
                 'stencilWriteMask': num(255), 'lighting': False, 'fogMode': -1}
        self.assertEqual(shaderlab.state_lines(state), [])
        self.assertEqual(shaderlab.state_lines({**state, 'zTest': num(0)}), ['ZTest Off'])


class OpenGLDepth(unittest.TestCase):
    def test_folded_depth_macros_are_written_for_both_directions(self):
        stages = cross.opengl(BIAS)
        notes = gl_depth.unfold(stages)
        vertex, fragment = (stages[s].finish() for s in ('vertex', 'fragment'))
        self.assertIn('max(-1.0, min(u_xlat1, 0.0));', vertex)
        self.assertIn('u_xlat1 = min(u_xlat2, u_xlat0.w);', vertex)
        self.assertIn('vs_TEXCOORD1 = max((1.0 - u_xlat0.z / _ProjectionParams.y) * _ProjectionParams.z, 0.0);', vertex)      # it goes into fog
        self.assertIn('float4 _ProjectionParams;', vertex)
        self.assertEqual(vertex.count('vs_TEXCOORD2 = u_xlat0.z;'), 1)                                                        # its use is unknown
        self.assertIn('(1.0 - u_xlat0.x) == 1.0', fragment)
        self.assertIn('u_xlatb0 = u_xlat0.x == 1.0;', fragment)                                                               # the OpenGL side is as it was
        self.assertEqual(notes, ['clip space depth used by the vertex program'])


class ComputeLayouts(unittest.TestCase):
    """The three ways Unity has stored a compute kernel, on invented records."""
    VARIANT = {'constantBuffers': [{'name': 'Globals', 'byteSize': 16, 'params': []}]}
    PROGRAM = {'code': [1], 'cbs': [{'name': 'Globals', 'bindPoint': 0}]}

    def kernels(self, kernel):
        return rebuild_compute.kernels({**self.VARIANT, 'kernels': [kernel]})[0]

    def test_2019_has_one_program_and_no_keywords(self):
        k = self.kernels({'name': 'Run', **self.PROGRAM})
        self.assertEqual((k['globalKeywords'], k['localKeywords'], k['variantIndices']), ([], [], [('', 0)]))
        self.assertEqual(k['uniqueVariants'][0]['cbVariantIndices'], [0])

    def test_2020_maps_keywords_to_programs(self):
        k = self.kernels({'name': 'Run', 'variantMap': [('', self.PROGRAM), ('FAST', {**self.PROGRAM, 'code': [2]})], 'globalKeywords': ['FAST'], 'localKeywords': []})
        self.assertEqual(k['variantIndices'], [('', 0), ('FAST', 1)])
        self.assertEqual([u['code'] for u in k['uniqueVariants']], [[1], [2]])

    def test_2022_is_left_as_it_is(self):
        unique = {**self.PROGRAM, 'cbVariantIndices': [0]}
        kernel = {'name': 'Run', 'uniqueVariants': [unique], 'variantIndices': [('', 0)], 'globalKeywords': [], 'localKeywords': []}
        self.assertEqual(self.kernels(kernel), kernel)


class DeclaredAgain(unittest.TestCase):
    """A shader may declare one of OpenGL's own variables once more, to promise which way the depth goes."""
    def fragment(self, declared, body):
        return cross.opengl('#ifdef FRAGMENT\n#version 420\n' + declared + '\nlayout(location = 0) in vec2 vs_TEXCOORD0;\nlayout(location = 0) out vec4 SV_Target0;\n'
                            'void main()\n{\n    SV_Target0 = vs_TEXCOORD0.xyxy;\n    ' + body + '\n    return;\n}\n#endif\n')['fragment'].finish()

    def test_the_depth_is_still_the_depth(self):
        plain = self.fragment('', 'gl_FragDepth = vs_TEXCOORD0.x;')
        self.assertIn(': SV_Depth;', plain)
        for way in ('layout(depth_less) ', 'layout(depth_greater) ', ''):
            self.assertEqual(self.fragment(way + 'out float gl_FragDepth;', 'gl_FragDepth = vs_TEXCOORD0.x;').strip(), plain.strip())

    def test_another_corner_is_refused(self):
        with self.assertRaisesRegex(cross.Unsupported, 'another corner'):
            self.fragment('layout(origin_upper_left) in vec4 gl_FragCoord;', 'SV_Target0.x = gl_FragCoord.y;')


class RefusedKernel(unittest.TestCase):
    """A kernel that cannot be read costs neither the others nor its own name."""
    def shader(self, *bad):
        one = lambda i: {**ComputeLayouts.PROGRAM, 'code': [i], 'cbVariantIndices': [0]}
        kernels = [{'name': n, 'uniqueVariants': [one(i)], 'variantIndices': [('', 0)], 'globalKeywords': [], 'localKeywords': []} for i, n in enumerate(('First', 'Second', 'Third'))]
        renderer = next(k for k, v in rebuild_compute.RENDERERS.items() if v == 'SPIR-V')

        def translate(variant, unique, language, widened):
            if unique['code'][0] in bad:
                raise rebuild.RebuildError('something new')
            return f'[numthreads(8, 1, 1)]\nvoid main() {{ /* {unique["code"][0]} */ }}\n'
        with tempfile.TemporaryDirectory() as d, mock.patch.object(rebuild_compute, 'translate', translate):
            target = Path(d) / 'Assets/Run.compute'
            target.parent.mkdir()
            got = rebuild_compute.rebuild_compute({'m_Name': 'Run', 'variants': [{'targetRenderer': renderer, **ComputeLayouts.VARIANT, 'kernels': kernels}]}, target, target.parent, None)
            return got, target.read_text(), sorted(p.name.split('_')[0] for p in target.parent.glob('Run_kernels/*.hlsl'))

    def test_the_others_come_back(self):
        got, text, files = self.shader(1)
        self.assertEqual(files, ['First', 'Third'])
        self.assertEqual(got['refused'], [('Second', 'RebuildError something new')])
        self.assertEqual([k['name'] for k in got['kernels']], ['First', 'Third'])
        self.assertEqual(re.findall(r'#pragma kernel (\w+)', text), ['First', 'Second', 'Third'])            # their numbers stay the same
        self.assertRegex(text, r'KERNEL_Second\)\n\t// This kernel was not recovered: it does nothing.\n\t\[numthreads\(1, 1, 1\)\]\n\tvoid Second\(\) \{\}\n#elif defined\(KERNEL_Third')

    def test_keywords_that_are_on_together_are_declared_apart(self):
        combos = ['', 'FAST', 'LOW', 'HIGH', 'FAST LOW', 'FAST HIGH', 'BIG']
        self.assertEqual(self.declared(combos, ['BIG']), ['multi_compile _ FAST', 'multi_compile _ HIGH LOW', 'multi_compile_local _ BIG'])
        self.assertEqual(self.declared(['ONE', 'TWO', 'THREE'], []), ['multi_compile _ ONE THREE TWO'])

    def declared(self, combos, local):
        kernel = {'name': 'Run', 'uniqueVariants': [{**ComputeLayouts.PROGRAM, 'cbVariantIndices': [0]}], 'variantIndices': [(c, 0) for c in combos],
                  'globalKeywords': sorted({k for c in combos for k in c.split()} - set(local)), 'localKeywords': local}
        renderer = next(k for k, v in rebuild_compute.RENDERERS.items() if v == 'SPIR-V')
        with tempfile.TemporaryDirectory() as d, mock.patch.object(rebuild_compute, 'translate', lambda *_: 'void main() {}\n'):
            target = Path(d) / 'Run.compute'
            rebuild_compute.rebuild_compute({'m_Name': 'Run', 'variants': [{'targetRenderer': renderer, **ComputeLayouts.VARIANT, 'kernels': [kernel]}]}, target, target.parent, None)
            return re.findall(r'#pragma (multi_compile.*)', target.read_text())

    def test_none_is_refused(self):
        self.assertEqual(self.shader()[0]['refused'], [])

    def test_all_are_refused(self):
        with self.assertRaisesRegex(rebuild.RebuildError, 'First: .*something new'):
            self.shader(0, 1, 2)


class PackedSpirv(unittest.TestCase):
    """Both versions of the SMOL-V packing, on a few invented instructions."""
    def packed(self, version):
        def var(v):
            out = bytearray()
            while v > 127:
                out.append(v & 127 | 128)
                v >>= 7
            return bytes(out + bytes([v]))

        def head(op, words):
            swapped, length = smolv.SWAPS.get(op, op), words - 1 - smolv.LONGER.get(op, 0)
            return var((swapped & 0xfff0) << 4 | swapped & 15 | (length & 15) << 4 | length >> 4 << 20)
        zig = lambda v: v * 2 if v >= 0 else -v * 2 - 1
        plain = (lambda v: v) if not version >> 24 else zig                  # the first version writes these unsigned
        body = head(71, 3) + var(plain(7)) + var(30) + head(248, 2) + var(zig(9)) + head(61, 4) + var(3) + var(zig(1)) + var(plain(3)) + head(249, 2) + var(zig(-2))
        return struct.pack('<6I', smolv.MAGIC, version, 0, 100, 0, (5 + 3 + 2 + 4 + 2) * 4) + body

    def test_both_versions_give_the_same_words(self):
        want = [3 << 16 | 71, 7, 30, 2 << 16 | 248, 9, 4 << 16 | 61, 3, 10, 7, 2 << 16 | 249, 12]
        for version in (0x00010000, 0x01010000):
            self.assertEqual(smolv.decode(self.packed(version))[5:], want, hex(version))


def wide(keyword):
    """A GL entry with a geometry program whose variant `keyword` hands one more varying on."""
    more = f'layout(location = 1) out vec4 gs_{keyword};\n' if keyword else ''
    taken = f'layout(location = 1) in vec4 gs_{keyword};\n' if keyword else ''
    return cross.opengl('''#ifdef VERTEX
#version 410
in vec4 in_POSITION0;
void main()
{
    gl_Position = in_POSITION0;
    return;
}
#endif
#ifdef FRAGMENT
#version 410
layout(location = 0) out vec4 SV_Target0;
''' + taken + '''void main()
{
    SV_Target0 = ''' + (f'gs_{keyword}' if keyword else 'vec4(1.0, 1.0, 1.0, 1.0)') + ''';
    return;
}
#endif
#ifdef GEOMETRY
#version 410
layout(points) in;
layout(points) out;
''' + more + '''layout(max_vertices = 1) out;
void main()
{
    gl_Position = gl_in[0].gl_Position;
    ''' + (f'gs_{keyword} = gl_in[0].gl_Position;' if keyword else '') + '''
    EmitVertex();
    return;
}
#endif
''')


class Linking(unittest.TestCase):
    def test_each_keyword_combination_agrees_on_its_own_varyings(self):
        programs = {k: wide(k) for k in ('', 'TEXCOORD4', 'TEXCOORD5')}
        variant = lambda stage, k: types.SimpleNamespace(program=programs[k][stage], keywords=frozenset({k} - {''}))
        stages = {s: [variant(n, k) for k in programs] for s, n in (('progGeometry', 'geometry'), ('progFragment', 'fragment'))}
        stages['progVertex'] = [variant('vertex', '')]
        sets = lambda *k: {frozenset({x} - {''}) for x in k}
        plan = types.SimpleNamespace(stages=stages, combos=sets(*programs), relevant={s: set().union(*(v.keywords for v in vs)) for s, vs in stages.items()})
        texts, fallback = rebuild.linked(plan)
        self.assertEqual([(k, r) for k, r, _, _ in texts['progVertex']], [(frozenset(), set())])     # the same in all, so picked by nothing
        for keywords, _, _, text in texts['progGeometry']:
            self.assertEqual([x for x in ('TEXCOORD4', 'TEXCOORD5') if f': {x};' in text], sorted(keywords))
        self.assertEqual(fallback['progGeometry'], next(t for k, _, _, t in texts['progGeometry'] if not k))


class OtherAPIs(unittest.TestCase):
    def test_subshader_of_another_api_is_left_out(self):
        form = lambda *types: {'m_SubShaders': [{'m_Passes': [{'m_Type': t} for t in x]} for x in types]}
        plan = object()
        self.assertEqual(rebuild.other_apis_only(form([0], [0], [0]), {(0, 0): None, (1, 0): plan, (2, 0): None}), {0, 2})
        self.assertEqual(rebuild.other_apis_only(form([0, 0], [1], []), {(0, 0): None, (0, 1): plan}), set())       # one pass draws; a UsePass and an empty one stay
        self.assertEqual(rebuild.other_apis_only(form([0]), {(0, 0): None}), set())                                 # nothing else would be left


class PassMacros(unittest.TestCase):
    def test_a_pass_macro_listed_as_a_keyword_is_not_declared(self):
        keys = ['SHADOWS_DEPTH', 'SHADOWS_CUBE', 'UNITY_PASS_SHADOWCASTER']
        variant = lambda *k: types.SimpleNamespace(keywords=frozenset(k), gpu_type=17)
        shipped = {stage: [variant(k, keys[2]) for k in keys[:2]] for stage in ('progVertex', 'progFragment')}
        old, us.stage_variants = us.stage_variants, lambda blob, p, stage, names: p.get(stage, [])
        try:
            made = plan.plan_pass(types.SimpleNamespace(platform=us.D3D11), shipped, keys, [0, 0, 0])
        finally:
            us.stage_variants = old
        self.assertEqual(made.declarations, ['#pragma multi_compile SHADOWS_CUBE SHADOWS_DEPTH'])
        self.assertEqual(made.defined, {keys[2]})
        self.assertEqual(sorted(map(sorted, made.combos)), [['SHADOWS_CUBE'], ['SHADOWS_DEPTH']])
        self.assertEqual(sorted(sorted(v.keywords) for v in made.stages['progVertex']), [['SHADOWS_CUBE'], ['SHADOWS_DEPTH']])


def glsl(fragment='SV_Target0 = vec4(0.0);', vertex='gl_Position = in_POSITION0;'):
    """A pass made up of the two bodies, as Unity writes OpenGL code."""
    shared = ''.join(f'uniform {t} {n};\n' for t, n in (('vec4', '_ZBufferParams'), ('vec4', '_LightProjectionParams'), ('sampler2D', '_CameraDepthTexture')))
    return (f'#ifdef VERTEX\n#version 410\n{shared}in vec4 in_POSITION0;\nlayout(location = 0) out vec4 vs_TEXCOORD0;\nvec4 u_xlat0;\n'
            f'void main()\n{{\n    vs_TEXCOORD0 = in_POSITION0;\n    {vertex}\n    return;\n}}\n#endif\n'
            f'#ifdef FRAGMENT\n#version 410\n{shared}layout(location = 0) in vec4 vs_TEXCOORD0;\nlayout(location = 0) out vec4 SV_Target0;\nvec4 u_xlat0;\nfloat u_xlat1;\nfloat u_xlat2;\nint u_xlati0;\n'
            f'void main()\n{{\n    {fragment}\n    return;\n}}\n#endif\n')


class DepthOfOtherAPIs(unittest.TestCase):
    def unfold(self, **bodies):
        stages = cross.opengl(glsl(**bodies))
        notes = gl_depth.unfold(stages)
        return notes, {s: '\n'.join(p.lines) for s, p in stages.items()}

    def refused(self, note, stage='fragment', **bodies):
        notes, text = self.unfold(**bodies)
        self.assertIn(note, notes)
        self.assertIn('#error Only OpenGL draws this program', text[stage])

    def test_an_ordinary_program_is_left_alone(self):
        notes, text = self.unfold()
        self.assertEqual(notes, [])
        self.assertNotIn('#error', text['vertex'] + text['fragment'])

    def test_the_distance_of_a_cube_shadow_is_turned_over(self):
        notes, text = self.unfold(fragment='u_xlat1 = _LightProjectionParams.y / vs_TEXCOORD0.x;\n    u_xlat1 = u_xlat1 + (-_LightProjectionParams.x);\n    SV_Target0 = vec4(u_xlat1);')
        self.assertEqual(notes, [])
        self.assertIn('u_xlat1 = 1.0 - u_xlat1;', text['fragment'])

    def test_a_clip_depth_of_its_own_is_refused(self):
        for line in ('u_xlat0 = in_POSITION0;\n    gl_Position.z = u_xlat0.w * 0.999999;\n    gl_Position.xyw = u_xlat0.xyw;',
                     'u_xlat0 = in_POSITION0;\n    gl_Position.z = u_xlat0.z + u_xlat0.w * 0.03;\n    gl_Position.xyw = u_xlat0.xyw;'):
            self.refused('a clip space depth set by the vertex program in an unknown way', 'vertex', vertex=line)

    def test_depth_written_or_read_raw_is_refused(self):
        self.refused('SV_Depth written in an unknown way', fragment='gl_FragDepth = vs_TEXCOORD0.z;')
        self.refused('a raw depth value used in an unknown way', fragment='u_xlat1 = texture(_CameraDepthTexture, vs_TEXCOORD0.xy).x;\n    SV_Target0 = vec4(u_xlat1 * 37.0);')

    def test_a_raw_depth_carried_round_a_loop_is_followed(self):
        loop = ('u_xlat2 = 0.0;\n    u_xlati0 = 0;\n    while(true){\n        if(u_xlati0 >= 3){break;}\n        SV_Target0 = vec4(u_xlat2);\n'
                '        u_xlat1 = texture(_CameraDepthTexture, vs_TEXCOORD0.xy).x;\n        u_xlat2 = u_xlat1;\n        u_xlati0 = u_xlati0 + 1;\n    }')
        self.refused('a raw depth value used in an unknown way', fragment=loop)
        linear = loop.replace('vec4(u_xlat2)', 'vec4(_ZBufferParams.z * u_xlat2)')
        self.assertEqual(self.unfold(fragment=linear)[0], [])

    def test_a_register_rebuilt_in_an_inner_loop_is_not_the_clip_depth_of_the_last_turn(self):
        inner = ('u_xlati0 = 0;\n    while(true){\n        if(u_xlati0 >= 3){break;}\n        for(int k = 0 ; k < 3 ; k++){\n            u_xlat0.xyz = in_POSITION0.xyz;\n'
                 '            u_xlat1 = u_xlat0.z;\n            u_xlat0 = in_POSITION0 + vec4(u_xlat1);\n            gl_Position = u_xlat0;\n        }\n        u_xlati0 = u_xlati0 + 1;\n    }')
        plain = lambda text: self.unfold(vertex='float u_xlat1;\n    int u_xlati0;\n    ' + text)[0]
        self.assertNotIn('clip space depth used by the vertex program', plain(inner))
        self.assertIn('clip space depth used by the vertex program', plain(inner.replace('u_xlat0.xyz = in_POSITION0.xyz;', 'u_xlat1 = 0.0;')))

    def test_the_other_direction_is_named_by_what_the_code_does(self):
        self.assertEqual(gl_depth.one_way('o0 = mul(unity_MatrixVP, r0);\nr1.x = _ProjectionParams.x * r0.y;'), set())
        for text, use in (('r0.x = r0.z * unity_FogParams.z;', 'fog'), ('a = tex.x + _LightProjectionParams.y;', 'a point light shadow'),
                          ('z = unity_LightShadowBias.x / w;', 'a shadow bias'), ('out float d : SV_Depth)', 'SV_Depth'),
                          ('r0.x = _CameraDepthTexture.Sample(s, v1.xy).x;', 'a depth texture'), ('r0.z = r0.z / _ProjectionParams.y;', 'the near or far plane'),
                          ('void frag(float4 _i0xyzw : SV_POSITION0)\n    o0.x = v0.z;', 'the fragment depth'),
                          ('gl_Position.z = r1.z * 1e-06;', 'a position depth of its own'),
                          ('out float4 _o0xyzw : SV_POSITION0)\n    o0.z = mad(-_Push, r0.w, r0.z);', 'a position depth of its own')):
            self.assertEqual(gl_depth.one_way(text), {use}, text)


class TranslatedForms(unittest.TestCase):
    def test_vulkan_gets_plain_globals_as_opengl_does(self):
        text = rebuild.plain_buffers('cbuffer UnityPerDraw : register(b0)\n{\n    float4 a : packoffset(c0);\n};\n')
        self.assertIn('#if defined(SHADER_API_D3D11)\n', text)
        self.assertNotIn('SHADER_API_VULKAN', text)

    def test_with_the_newer_compiler_each_stage_has_a_buffer_of_its_own(self):
        block = 'cbuffer UnityPerDraw : register(b0)\n{\n    float4 a : packoffset(c0);\n};\n'
        text = rebuild.plain_buffers(block, True)
        self.assertLess(text.index('defined(SHADER_API_D3D11)'), text.index('defined(UNITY_COMPILER_DXC)'))
        self.assertIn('cbuffer name##_fragment : register(slot)', text)
        self.assertLess(text.index('SHADER_STAGE_FRAGMENT'), text.index('name##_program'))          # Unity defines the vertex stage in every stage
        self.assertNotIn('UNITY_COMPILER_DXC', rebuild.plain_buffers(block))

    def test_a_coarse_derivative_stays_coarse_and_asks_for_shader_model_5(self):
        text = cross.opengl(glsl(fragment='SV_Target0 = dFdxCoarse(vs_TEXCOORD0);'))['fragment']
        self.assertIn('ddx_coarse(', '\n'.join(text.lines))
        self.assertTrue(cross.SM5.search('\n'.join(text.lines)))

    def test_control_points_copied_under_other_names_are_refused(self):
        stages = cross.opengl(TESSELLATION)
        cross.links({k: [v] for k, v in stages.items()})
        renamed = cross.opengl(TESSELLATION.replace('hs_TEXCOORD0', 'hs_TEXCOORD11'))
        with self.assertRaisesRegex(cross.Unsupported, 'under other names'):
            cross.links({k: [v] for k, v in renamed.items()})

    def test_vulkan_names_varyings_by_location_where_there_is_tessellation(self):
        module = assembled((15, 0, 1, *string('main'), 10), (5, 10, *string('vs_TEXCOORD0')), (71, 10, 30, 1),
                           (19, 2), (33, 3, 2), (22, 4, 32), (23, 5, 4, 4), (32, 6, 3, 5), (59, 6, 10, 3), (54, 2, 1, 0, 3), (248, 30), (253,), (56,))
        names = types.SimpleNamespace()
        self.assertIn(': TEXCOORD0;', spirv.Vulkan(module, names, False).finish())
        self.assertIn(': TEXCOORD11;', spirv.Vulkan(module, names, False, True).finish())
        keep, made = (spirv.smolv.programs, spirv.Names, spirv.Vulkan), []
        entry = lambda model: assembled((15, model, 1, *string('main')))
        spirv.Names = lambda *a: None
        spirv.Vulkan = lambda words, names, flips, located: made.append(located) or types.SimpleNamespace(stage=len(made))
        try:
            for models in ((0, 4), (0, 1, 2, 4)):
                spirv.smolv.programs = lambda code, m=models: [entry(x) for x in m]
                spirv.vulkan(b'', None, [])
        finally:
            spirv.smolv.programs, spirv.Names, spirv.Vulkan = keep
        self.assertEqual(made, [False] * 2 + [True] * 4)


# a point in, a quad out, with SV_PrimitiveID: compiled by fxc from a test shader, names stripped
PRIMITIVE_ID_GEOMETRY = (b'c-p;E&1+LZ5TD&`Umj^`YK)#l0$zIX6j6FIrAc2KD1EiBloZtBp=b(TLhZTd(hm?1LJ>TP5)VCk5DL;iq$lt8;8kbd&Lo@1Cbl3Q7<RsQ<~LJs&epz1PtFd0'
           b'eVh7x=fS<h<Glq10HqMX;CmnW9Qi#O8_E3ASCmJQ(G9y`iQ)~*g#y4n^vJNE>~Ax6O|P+b<=BaHIe=rf<=FoRNuiLeZ7j!0W3>@4K`ma4S73FnS&QS9dg^Mo'
           b'UbnVeJDZI<bUJY||M0}=ndqIbZ+<^|dN<=%|KjQ2%~P4WYNF@UPTmO36!y>2oxl#%Nfzds+X28bW`4keTOp`*OpOl9-8!Pvf47id;FuSa<-R^PFh*>mS6J7q'
           b'w^=t<*MNY%!k7AdhW{R=t{Z91r&FL_QqA&Y_m55VS5Oz3e46DV%7*1O%2e|?*Ph0e6v5WX@7lR2PtBy_=_8zHmi=ra3NP3e<n0^XEq9&M?5AGVM%m986_G3W'
           b'mH5R@lLcHeny@}!+)d<9d4HVyPYL;Vp+Amh5zNTOG$y&4XJ)R_8<l#PP`+RsaSqx7!CEljzeWUibz<WL`>5EvpEu545x21l&l@<qaQdoB(^xP3!LfP<e3b5h'
           b'@^2ToXU~od???~Wk@4(EGk#`3ob1RKr#(Az<FY%-;{G%L|8aNkS#HI}3fy}hf~Ee)z3U<Ot_Q?r?_FQ=-u2b)y()ao_uhw_x&m(MlDPTelm|C81UGdJH@M@-'
           b'k1_2pw}Gqf')


class PackedRegisters(unittest.TestCase):
    """Two values that share a register each keep their name and their type on the way to the next stage."""
    def read(self, dxbc):
        if not rebuild.D3DASM.is_file():
            self.skipTest('d3dasm is not there')
        with tempfile.TemporaryDirectory() as out:
            keep, rebuild.CACHE = rebuild.CACHE, Path(out)
            try:
                return rebuild.decompile(dxbc, 'test')
            finally:
                rebuild.CACHE = keep

    def test_a_hull_program(self):
        text = self.read(d3d11_samples.HULL)
        for part in ('float2 _i1zw : TEXCOORD1;', 'float2 _o1zw : TEXCOORD1;', 'int _o3y : TEXCOORD4;', '_cp.o1.xy = patch[r0_2]._i1zw;', '_point._o1zw = (_cp.o1.zw);',
                     '_point._o3y = asint(_cp.o3.y);', '_patch.pc0_y[1].x = patch[2]._i2w;'):
            self.assertIn(part, text)

    def test_a_geometry_program(self):
        text = self.read(d3d11_samples.GEOMETRY)
        for part in ('uint2 o3;', '_vertex.o3.x = ', '_vertex.o3.y = ', '_emit._o1zw = (_vertex.o1.zw);', '_emit._o3y = asint(_vertex.o3.y);'):
            self.assertIn(part, text)

    def test_code_behind_a_loop_with_two_exits_runs_after_both(self):
        text = self.read(d3d11_samples.TWO_EXITS)
        self.assertEqual(text.count('return;'), 1)
        self.assertEqual(text.count('_stored = '), 1)
        depth = lambda word: text[text.index('void main('):text.index(word)].count('{') - text[text.index('void main('):text.index(word)].count('}')
        self.assertEqual(depth('_stored = '), 2)          # the program's block and the store's own: neither the loop nor the branch around it
        self.assertGreater(depth('break;'), 2)

    def test_early_depth_tests_stay(self):
        self.assertTrue(rebuild.early_depth(d3d11_samples.EARLY_DEPTH))
        for other in (d3d11_samples.TWO_EXITS, d3d11_samples.HULL, d3d11_samples.GEOMETRY):
            self.assertFalse(rebuild.early_depth(other))
        self.assertIn('[earlydepthstencil]\nvoid main(', self.read(d3d11_samples.EARLY_DEPTH))

    def test_the_patch_function_is_not_precise_outside_direct3d(self):
        head, tail = 'HsInput main(InputPatch<HsInput, 3> patch)\n{\n    precise float r0;\n}\n', 'HsConstants constants(InputPatch<HsInput, 3> patch)\n{\n    precise int r0;\n}\n'
        text = rebuild.loose_patch_function(head + tail)
        self.assertEqual(text, head + '#if !defined(SHADER_API_D3D11) // the code Unity makes for Vulkan is invalid with it\n#define precise\n#endif\n' + tail + '#undef precise\n')
        for same in (head, head + tail.replace('precise ', '')):
            self.assertEqual(rebuild.loose_patch_function(same), same)


class PrimitiveId(unittest.TestCase):
    def test_the_primitive_id_is_a_parameter_of_its_own_and_no_member_of_a_vertex(self):
        if not rebuild.D3DASM.is_file():
            self.skipTest('d3dasm is not there')
        dxbc = zlib.decompress(base64.b85decode(PRIMITIVE_ID_GEOMETRY))
        with tempfile.TemporaryDirectory() as out:
            keep, rebuild.CACHE = rebuild.CACHE, Path(out)
            try:
                text = rebuild.decompile(dxbc, 'test')
            finally:
                rebuild.CACHE = keep
        self.assertIn('uint vPrim_raw : SV_PrimitiveID', text)
        self.assertEqual(text.count('SV_PrimitiveID'), 1)


class Report(unittest.TestCase):
    def test_a_depth_use_that_was_not_recognised_reaches_the_report(self):
        try:
            import raw_files
        except ImportError:
            self.skipTest('UnityPy is not installed')
        tree = {'m_ParsedForm': {'m_Name': 'Lab/Depth'}}
        sf = types.SimpleNamespace(name='level0', objects={1: types.SimpleNamespace(read_typetree=lambda: tree)})
        keep = raw_files.shader_tools
        for found in (['a raw depth value used in an unknown way'], None):
            entry = {'programs': 2, **({'depth_not_recognised': found} if found else {})}
            raw_files.shader_tools = lambda: types.SimpleNamespace(rebuild=lambda *a, e=entry: e)
            try:
                with tempfile.TemporaryDirectory() as out:
                    r = types.SimpleNamespace(a=types.SimpleNamespace(no_shaders=False), out=Path(out), w=types.SimpleNamespace(folder=lambda p: (Path(out) / p).mkdir(parents=True, exist_ok=True)),
                                              variants={}, d3dasm=None, stats=collections.Counter(), notes=collections.defaultdict(list))
                    raw_files.shader(r, sf, 1, types.SimpleNamespace(rel='Assets/A.shader', guid='0' * 32))
                    self.assertEqual(dict(r.notes), {'shader that only OpenGL draws in full: a depth use was not recognised': ['Lab/Depth: a raw depth value used in an unknown way']} if found else {})
                    self.assertEqual(r.stats['shader programs decompiled'], 2)
                    entry, found = {'programs': 2, 'reversed_depth_only': ['fog']}, None
                    r.notes.clear()
                    raw_files.shader_tools = lambda: types.SimpleNamespace(rebuild=lambda *a: entry)
                    raw_files.shader(r, sf, 1, types.SimpleNamespace(rel='Assets/A.shader', guid='0' * 32))
                    self.assertEqual(dict(r.notes), {'shader that OpenGL and OpenGL ES draw differently: its code is for a reversed depth buffer': ['Lab/Depth: fog']})
            finally:
                raw_files.shader_tools = keep


class ReducedPrecision(unittest.TestCase):
    def test_glsl_qualifiers_become_minimum_precision_types(self):
        stages = cross.opengl(GLSL)
        shared = cross.links({k: [v] for k, v in stages.items()})
        v, f = stages['vertex'].finish(shared), stages['fragment'].finish(shared)
        for line in ('min16float4 _Tint;', 'static min16float4 vs_COLOR0;', 'static float4 in_POSITION0;'):
            self.assertIn(line, v)
        for line in ('min16float _Count;', 'Texture2D<min10float4> _MainTex;', 'static min16float3 u_xlat16_0;',
                     'static min16int u_xlati16_1;', 'static float u_xlat2;', 'min16float4 m0 : SV_Target0;'):
            self.assertIn(line, f)
        # a constructor has the precision of what goes in, and a constant that of the other side
        self.assertIn('(min16float3)_Count', f)
        self.assertIn('min16float3(0.25, 0.5, 1.0)', f)
        self.assertIn('(min16int)u_xlat16_0.x', f)

    def test_a_constant_that_16_bits_would_change_stays_full(self):
        self.assertTrue(cross.half_holds('0.25') and cross.half_holds('100.0'))
        self.assertFalse(cross.half_holds('0.1'))
        low = cross.E('a', cross.replace(cross.num('float', 2), low='min16float'))
        self.assertEqual(cross.matched(low, cross.E('float2(0.1, 0.5)', cross.num('float', 2)))[2], '')
        self.assertEqual(cross.matched(low, cross.E('b', cross.num('float', 2)))[1].text, 'b')

    def test_metal_types_keep_their_width_and_casts_still_widen(self):
        text = cross.Metal(METAL, 'fragment').finish()
        for line in ('min16uint m', 'min16float3 m', 'min16int u_xlati16_0;', '(min16int)(((int)in_TEXCOORD0) + 2)'):
            self.assertIn(line, text)
        self.assertIn('3 < ((int)u_xlati16_0)', text)             # `0x3` would compare unsigned in HLSL
        self.assertIn('float3(0.25, 0.25, 0.25)', text)
        self.assertNotIn('min16float3(0.25', text)

    def test_relaxed_precision_marks_values_and_members(self):
        module = types.SimpleNamespace(decor={5: {0: []}}, fields={7: {1: {0: []}}})
        relaxed = lambda *a: spirv.Vulkan.relaxed(module, *a)
        self.assertEqual(relaxed(cross.num('float', 3), 5).text, 'min16float3')
        self.assertEqual(relaxed(cross.num('uint'), 6).text, 'uint')
        self.assertEqual(relaxed(cross.num('int'), 7, 1).text, 'min16int')
        self.assertEqual(relaxed(cross.num('int'), 7, 0).text, 'int')

    def test_direct3d_fields_are_declared_at_the_precision_they_are_read_with(self):
        field = lambda name, offset, cols: us.Param(name=name, offset=offset, kind='float', rows=1, cols=cols, array=0, matrix=False)
        buffer = us.ConstantBuffer('$Globals', 32, {'_Color': field('_Color', 0, 4), '_Count': field('_Count', 16, 1), '_Full': field('_Full', 24, 1)})
        maps = {0: naming.BufferMap(buffer)}
        left = naming._minimum_precision(maps, '// minimum precision: cb0[0].x min16float\n// minimum precision: cb0[1].x min16float\n// minimum precision: cb0[1].y min16int\nrest\n')
        self.assertEqual(left, 'rest\n')
        kinds = {p.offset: p.kind for p in maps[0].buffer.params.values()}
        self.assertEqual(kinds, {0: 'min16float', 16: 'min16float', 20: 'min16int', 24: 'float'})
        self.assertEqual(buffer.params['_Count'].kind, 'float')             # the shared record is left alone
        declared = '\n'.join(naming.buffer_declarations(maps[0].buffer, 0, set()))
        for line in ('min16float4 _Color;', 'min16float _Count;', 'min16int ', 'float _Full;'):
            self.assertIn(line, declared)


METAL_KERNEL = """head #include <metal_stdlib>
#include <metal_texture>
using namespace metal;
struct Out_Type { uint value[2]; };
struct App_Type { uint value[1]; };
struct TGSM0_Type { uint value[1]; };
%s
kernel void computeMain(
    device Out_Type *Out [[ buffer(0) ]],
    device App_Type *App [[ buffer(1) ]],
    device uint *Raw [[ buffer(2) ]],
    const device uint *Small [[ buffer(3) ]],
    device uint *Row [[ buffer(4) ]],
    device atomic_uint* App_counter [[ buffer(5) ]],
    uint3 mtl_ThreadID [[ thread_position_in_grid ]])
{
    constexpr sampler sampler_point_repeat(filter::nearest,address::repeat);
    float u_xlat0;
    uint u_xlatu1;
    threadgroup TGSM0_Type TGSM0[64];
%s
    return;
}
"""


class MetalKernels(unittest.TestCase):
    def body(self, code, helpers=''):
        return cross.Metal(METAL_KERNEL % (helpers, code), 'compute', (8, 4, 1)).finish()

    def test_buffers_group_memory_and_the_entry(self):
        text = self.body("""TGSM0[mtl_ThreadID.x].value[(0x0 >> 2)] = 0x3u;
            threadgroup_barrier(mem_flags::mem_threadgroup);
            simdgroup_barrier(mem_flags::mem_device | mem_flags::mem_texture);
            threadgroup_barrier(mem_flags::mem_threadgroup | mem_flags::mem_device);
            Raw[(u_xlatu1 >> 2) + 1] = Out[0x1].value[(0x4 >> 2) + 0];""")
        for line in ('[numthreads(8, 4, 1)]', 'gl_GlobalInvocationID_in : SV_DispatchThreadID', 'groupshared uint TGSM0[64];', 'TGSM0[gl_GlobalInvocationID.x] = 0x3u;', 'RWStructuredBuffer<Out_Type> Out;',
                     'RWByteAddressBuffer Raw;', 'GroupMemoryBarrierWithGroupSync();', 'DeviceMemoryBarrier();', 'AllMemoryBarrierWithGroupSync();', 'Raw.Store('):
            self.assertIn(line, text)

    def test_elements_of_one_number_are_declared_as_it(self):
        self.assertEqual(cross.only_values('Out[In[k].value[0]].value[(0 >> 2)] = In[Out[1].value[0]].value[0];', 'Out'), 'Out[In[k].value[0]] = In[Out[1]].value[0];')
        text = cross.plain_elements('struct u0_element { int value[1]; };\nRWStructuredBuffer<u0_element> Out : register(u0);\nInterlockedMin(Out[i.x].value[0u >> 2u], v, old);\n')
        self.assertEqual(text, 'RWStructuredBuffer<int> Out : register(u0);\nInterlockedMin(Out[i.x], v, old);\n')
        self.assertIsNone(cross.only_values('Item x = Out[3];', 'Out'))             # used as a whole: it stays a struct

    def test_a_table_of_constants(self):
        text = self.body('u_xlat0 = ImmCB_0[int(u_xlatu1)].y;', 'constant float4 ImmCB_0[2] =\n{\n\tfloat4(1.0,0.0,0.0,0.0),\n\tfloat4(0.0,1.0,0.0,0.0)\n};')
        self.assertIn('static const float4 ImmCB_0[2] = {float4(1.0, 0.0, 0.0, 0.0), float4(0.0, 1.0, 0.0, 0.0)};', text)

    def test_typed_buffers_are_told_from_raw_ones(self):
        text = self.body("""u_xlat0 = as_type<float>(Small[(u_xlatu1)]);
            Row[(u_xlatu1)] = as_type<uint>(float(u_xlat0));
            Row[(u_xlatu1)] = as_type<uint>(float(u_xlat0));""")
        for line in ('Buffer<float> Small;', 'RWBuffer<float> Row;', 'Row[u_xlatu1] = asfloat('):
            self.assertIn(line, text)
        self.assertEqual(text.count('Row[u_xlatu1] ='), 1)                    # Unity writes the same value once for each part
        with self.assertRaisesRegex(cross.Unsupported, 'more than one value'):
            self.body('Row[(u_xlatu1)] = as_type<uint>(u_xlat0); Row[(u_xlatu1)] = u_xlatu1;')

    def test_counting_bits_of_a_signed_number(self):
        text = self.body('int u_xlati2; u_xlati2 = ctz(int(u_xlatu1)); u_xlati2 = clz(u_xlati2); u_xlatu1 = clz(u_xlatu1); u_xlatu1 = bitFieldExtractU(0x5u, 0x9u, 0x3u); u_xlati2 = bitFieldExtractI(5, 9, 3);')
        for line in ('u_xlati2 = (int)firstbitlow((uint)((int)u_xlatu1));', 'u_xlati2 = (int)(31 - firstbithigh((uint)u_xlati2));', 'u_xlatu1 = 31 - firstbithigh(u_xlatu1);',
                     'u_xlatu1 = gl_field(0x5u, 0x9u, 0x3u);', 'u_xlati2 = gl_field(5, 9, (int)3);'):
            self.assertIn(line, text)

    def test_counters_and_atomics(self):
        text = self.body("""u_xlatu1 = atomic_fetch_add_explicit(App_counter, 1, memory_order::memory_order_relaxed);
            u_xlatu1 = atomic_fetch_sub_explicit(App_counter, 1, memory_order::memory_order_relaxed) - 1;
            atomic_fetch_min_explicit(reinterpret_cast<threadgroup atomic_int *>(&TGSM0[0x1].value[int(0x0) >> 2]), int(u_xlatu1), memory_order::memory_order_relaxed);
            atomic_fetch_max_explicit(reinterpret_cast<device atomic_int *>(&Raw[0x4 >> 2]), int(u_xlatu1), memory_order::memory_order_relaxed);
            atomic_fetch_max_explicit(reinterpret_cast<device atomic_uint *>(&Raw[0x8 >> 2]), u_xlatu1, memory_order::memory_order_relaxed);
            {
                uint compare_value = 0x0u;
                atomic_compare_exchange_weak_explicit(reinterpret_cast<device atomic_uint *>(&Out[0x2].value[0x0 >> 2]), &compare_value, 0x9u, memory_order::memory_order_relaxed, memory_order::memory_order_relaxed);
                u_xlatu1 = compare_value;
            }""")
        for line in ('App.IncrementCounter()', '(App.DecrementCounter() + 1u) - 1', 'groupshared int TGSM0[64];', 'InterlockedMin(TGSM0[1],', 'Raw.InterlockedMax(', 'InterlockedCompareExchange(Out[2]'):
            self.assertIn(line, text)
        self.assertRegex(text, r'InterlockedCompareExchange\([^;]*, compare_value, 0x9u, atomic_(\d+)\);\s*compare_value = atomic_\1;')
        call = 'atomic_fetch_min_explicit(reinterpret_cast<device atomic_%s *>(&Out[0x1].value[0x0 >> 2]), %s, memory_order::memory_order_relaxed);'
        with self.assertRaisesRegex(cross.Unsupported, 'signed and unsigned'):  # one declaration cannot serve both
            self.body(call % ('int', 'int(u_xlatu1)') + call % ('uint', 'u_xlatu1'))


# a loop counter and a bit pattern in float registers, as HLSLcc writes them; `.x` of one holds a float
BITS = '''#ifdef FRAGMENT
#version 310 es
in highp vec2 vs_TEXCOORD0;
layout(location = 0) out highp vec4 SV_Target0;
highp vec2 u_xlat1;
highp vec2 u_xlat2;
highp vec4 u_xlat3;
uint u_xlatu4;
void main()
{
    u_xlat1.y = 4.20389539e-45;
    u_xlat2.x = 0.0;
    u_xlat2.y = vs_TEXCOORD0.x;
    while(true){
        if(floatBitsToInt(u_xlat2.x) >= 3){break;}
        u_xlat1.x = u_xlat2.y * 1.70000005;
        u_xlat2.xy = vec2(u_xlat1.y, u_xlat1.x);
        u_xlat2.x = intBitsToFloat(floatBitsToInt(u_xlat2.x) + 1);
    }
    u_xlatu4 = uint(vs_TEXCOORD0.y);
    u_xlat3.x = float(u_xlatu4);
    u_xlat3.y = sin(u_xlat3.x);
    SV_Target0 = vec4(u_xlat2.y, u_xlat3.y, -4.20389539e-45, 1.0);
    return;
}
#endif
'''


class IntegerBits(unittest.TestCase):
    def test_a_register_that_holds_integer_bits_is_declared_uint(self):
        text = cross.opengl(BITS)['fragment'].finish()
        for line in ('static uint2 u_xlat1;', 'static uint2 u_xlat2;', 'u_xlat1.y = 0x00000003u;', 'while (true)', 'if (asint(u_xlat2.x) >= 3)',
                     'u_xlat1.x = asuint(asfloat(u_xlat2.y) * 1.70000005);', 'u_xlat2.xy = uint2(u_xlat1.y, u_xlat1.x);', 'u_xlat2.x = asuint(asint(u_xlat2.x) + 1);',
                     'asfloat(u_xlat2.y), ', 'asfloat(0x80000003u)'):
            self.assertIn(line, text)
        self.assertIn('static float4 u_xlat3;', text)               # only ever a float: left as it was
        self.assertIn('u_xlat3.x = (float)u_xlatu4;', text)

    def test_a_number_made_from_an_integer_is_converted_not_taken_for_bits(self):
        body, carriers = bits.keep('void gl_main()\n{\n\tfloat r1;\n\tuint u2;\n\tint i3;\n\tr1 = (float)(u2);\n\ti3 = asint(r1);\n}', set())
        self.assertEqual(carriers, {'r1'})
        self.assertIn('r1 = asuint((float)(u2));', body)

    def test_bits_that_cannot_be_followed_are_refused(self):
        with self.assertRaisesRegex(ValueError, 'function'):
            bits.keep('float fn(float a)\n{\n\treturn a;\n}\nvoid gl_main()\n{\n\tfloat r1;\n\tr1 = fn(asfloat(3u));\n}', set())

    def test_integer_parameters_of_a_function_are_no_concern(self):
        body = 'uint fn(inout uint a, inout int b)\n{\n\treturn a >> asuint(b);\n}\nvoid gl_main()\n{\n\tfloat r1;\n\tr1 = asfloat(3u);\n}'
        self.assertEqual(bits.keep(body, set())[1], {'r1'})

    def test_spirv_writes_a_denormal_by_its_bits(self):
        for word in (3, 0x80000000, 0x7fc00000):
            self.assertEqual(spirv.Vulkan.real(None, word).text, f'asfloat(0x{word:08x}u)')
        self.assertEqual(spirv.Vulkan.real(None, 0x3f800000).text, '1.0')


# nointerpolation uint2 and float that share a register, out of a vertex program and into a fragment program:
# compiled by fxc from a test shader, names stripped
SHARED_REGISTER_VERTEX = (b'c-nPRJx{`55WZ3nsYbBMVvHfUI5-gp7YIT{n<yoeR7_0JfykthI4~HavmfyXI2srJf}<n;6$b|6q(0ZaZz&BDE_e6b^WHsoU^GkR`<LwR+vmx7{O;`e`upKWA)+gl2wz%<y~8#Dn)Xih32_uQ4eQY8'
                          b'qY9sl6J3OG?gyB9Aw0r-*sZ{(1lN6opk~=-!?dbYwd(s@d(_x&mMyDpknOabcK5Q~GY#tZ`xbO{#5>ki6aAE+F4$3Ez9Q?h9<GG+MrVk}_!9itm}l=A^&-R<!Q^`!f?j#d`0r(|h+D~=_f5lEpmkFz'
                          b'mw$|!j#w4@pCTV-QohDExH;r9E{PcXM!4T5Rvwbacha7hv)OV)nygFQy|tKMne+T49`}D;8s|}9p2Q?y4d~(AiH+*qOApLZ0{FbU`>3b#4{w3>XcKsu@i~jIujDvyl_;T$+iBw7N|9(yc+Qt0Ll-)<'
                          b'8}Ikzek=I<X60L17d;%Jm>$BQDNzdXc}8A4D6sz+4Dtm)e<Yt%)&')
SHARED_REGISTER_FRAGMENT = (b'c-nJ`aB_ZnNuFh|X`#=KyE%*j3mOkIGB7Zd010Lwtpmh!fcOFsdj`AvWiUX*Ie<8T0RkAIVj#c|#4!vAzzCCPhKMsl#hIaO78VAE;IQ}r|6tD$Pk%p#5Z4H2fBzsChSjTA`vdLMfvN-9r+{QGvVB1P'
                            b'A&EulsU<*7!5%I_Aon@|u{sbZaWF6&2?&7A0I{8*>{Or;pA-bZW&r)f1QH8lU|=<3fQY$4)mbnwa2Y|>xk2TafQC0VG*~k*G}yx2V+Pdg1XZU6)e919f{HPM9K_IIZwF)o0O$%Sr2')


class SharedRegister(unittest.TestCase):
    def test_a_float_behind_integers_in_one_register_keeps_its_lane(self):
        if not rebuild.D3DASM.is_file():
            self.skipTest('d3dasm is not there')
        with tempfile.TemporaryDirectory() as out:
            keep, rebuild.CACHE = rebuild.CACHE, Path(out)
            try:
                vertex, fragment = (rebuild.decompile(zlib.decompress(base64.b85decode(x)), 'test') for x in (SHARED_REGISTER_VERTEX, SHARED_REGISTER_FRAGMENT))
            finally:
                rebuild.CACHE = keep
        self.assertIn('precise uint3 o1 = (uint3)0;', vertex)
        self.assertIn('out nointerpolation float _o1z : TEXCOORD1', vertex)          # else fxc gives it a register of its own
        self.assertIn('asuint(_i1z)', fragment)


class Interpolation(unittest.TestCase):
    def test_an_output_takes_the_mode_its_reader_declares(self):
        vertex = 'void vert(out float2 _o1xy : TEXCOORD1, out nointerpolation float _o2z : TEXCOORD2, out float2 _o10xy : TEXCOORD10)'
        reader = 'void frag(noperspective float2 _i1xy : TEXCOORD1, nointerpolation float _i2z : TEXCOORD2, float2 _i10xy : TEXCOORD10)'
        self.assertEqual(rebuild.interpolated('out float4 _o0xyzw : SV_POSITION0', ['noperspective float4 _i0xyzw : SV_POSITION0']), 'out float4 _o0xyzw : SV_POSITION0')
        self.assertEqual(rebuild.interpolated(vertex, [reader]), vertex.replace('out float2 _o1xy', 'out noperspective float2 _o1xy'))
        self.assertEqual(rebuild.interpolated(vertex, [reader, reader.replace('noperspective', 'centroid')]), vertex)


class ConstantBranch(unittest.TestCase):
    def test_a_loop_wrapped_in_if_true_loses_the_wrapper(self):
        text = cross.opengl("""#ifdef FRAGMENT
#version 410
layout(location = 0) out vec4 SV_Target0;
int u_xlati0;
void main()
{
    u_xlati0 = 0;
    while(true){
        if(true){
            u_xlati0 = u_xlati0 + 1;
            if(u_xlati0 < 4){continue;}
            break;
        } else {
            break;
        }
    }
    SV_Target0 = vec4(float(u_xlati0));
    return;
}
#endif
""")['fragment'].finish()
        self.assertNotIn('if (true)', text)
        self.assertEqual(text.count('break;'), 1)

    def test_spirv_takes_the_side_of_a_constant_condition(self):
        # label 11 is a loop whose first block branches on `true`: the body continues, the other side leaves
        module = assembled((15, 4, 1, *string('main')), (19, 2), (33, 3, 2), (20, 4), (41, 4, 5),
                           (54, 2, 1, 0, 3), (248, 10), (249, 11), (248, 11), (246, 14, 13, 0), (250, 5, 12, 14),
                           (248, 12), (249, 13), (248, 13), (249, 11), (248, 14), (253,), (56,))
        text = spirv.Vulkan(module, types.SimpleNamespace()).finish()
        self.assertIn('while (true)', text)
        self.assertNotIn('if (true)', text)

    def test_a_loop_left_from_inside_two_switches_ends(self):
        # HLSL's `break` in a switch only leaves the switch
        module = assembled(
            (15, 4, 1, *string('main'), 2, 3), (16, 1, 7), (71, 2, 14), (71, 2, 30, 0), (71, 3, 30, 0), (19, 4), (33, 5, 4), (21, 6, 32, 1), (20, 7), (32, 8, 1, 6),
            (32, 9, 3, 6), (32, 10, 7, 6), (59, 8, 2, 1), (59, 9, 3, 3), (43, 6, 11, 0), (43, 6, 12, 1), (43, 6, 13, 9), (54, 4, 1, 0, 5), (248, 14), (59, 10, 15, 7),
            (59, 10, 16, 7), (62, 15, 11), (62, 16, 11), (249, 17), (248, 17), (246, 18, 19, 0), (249, 20), (248, 20), (61, 6, 21, 16), (177, 7, 22, 21, 13),
            (250, 22, 23, 18), (248, 23), (61, 6, 24, 2), (247, 25, 0), (251, 24, 25, 1, 26, 2, 27), (248, 26), (62, 15, 13), (249, 18), (248, 27),
            (128, 6, 28, 24, 21), (247, 29, 0), (251, 28, 29, 5, 30), (248, 30), (62, 15, 12), (249, 18), (248, 29), (61, 6, 31, 15), (128, 6, 32, 31, 12),
            (62, 15, 32), (249, 25), (248, 25), (249, 19), (248, 19), (128, 6, 33, 21, 12), (62, 16, 33), (249, 17), (248, 18), (61, 6, 34, 15), (62, 3, 34), (253,),
            (56,))
        lines = [x.strip() for x in spirv.Vulkan(module, types.SimpleNamespace()).finish().split('\n')]
        inner, outer = sorted({x.split()[0] for x in lines if x.endswith('_loop = true;')}, key=lambda x: -lines.index(f'{x} = false;'))
        at = lines.index(f'{inner} = true;')
        self.assertEqual([x for x in lines[at:] if x not in '{}'][:7], [f'{inner} = true;', 'break;', f'if ({inner})', f'{outer} = true;', 'break;', 'i1 = i1 + 1;', 'break;'])
        self.assertEqual(lines[lines.index(f'if ({outer})') + 2], 'break;')
        self.assertLess(lines.index(f'{outer} = false;'), lines.index('switch (in_TEXCOORD10)'))


class SampledPrecision(unittest.TestCase):
    def test_a_texture_is_reduced_only_where_what_it_returns_is(self):
        code = [(61, [1, 10, 20]), (87, [2, 11, 10, 9])]        # load the texture 20, sample it
        sampled = lambda decor: spirv.Vulkan.sampled_low(types.SimpleNamespace(code=code, decor=decor))
        self.assertEqual(sampled({20: {0: []}, 10: {0: []}}), set())        # the mark of a plain `sampler2D`
        self.assertEqual(sampled({11: {0: []}}), {20})

    def test_bits_of_a_reduced_value_are_taken_after_widening(self):
        low = cross.E('a', cross.replace(cross.num('float', 2), low='min16float'))
        self.assertEqual(spirv.Vulkan.cast(types.SimpleNamespace(), low, 'uint').text, 'asuint((float2)a)')
        self.assertEqual(spirv.Vulkan.fit(None, low, cross.num('float', 2)), '(float2)a')
        self.assertEqual(spirv.Vulkan.fit(None, low, low.t), 'a')


class SamplerStates(unittest.TestCase):
    def test_two_equal_samples_in_a_block_tell_of_two_states(self):
        sample = 'a = _MainTex.Sample(sampler_MainTex, uv);'
        other = sample.replace('a =', 'b =')
        self.assertTrue(cross.sampled_twice(f'{sample}\n\t{other}'))
        for between in ('uv = uv * 2.0;', '}', 'else'):
            self.assertFalse(cross.sampled_twice(f'{sample}\n{between}\n{other}'), between)
        self.assertFalse(cross.sampled_twice('uv = _MainTex.Sample(sampler_MainTex, uv);\nb = _MainTex.Sample(sampler_MainTex, uv);'))


class TextureDirection(unittest.TestCase):
    def test_a_folded_grab_position_is_named_from_either_side(self):
        direct3d = 'void vert(out float4 _o0xyzw : SV_POSITION0)\n{\n    o0 = r0_2;\n    r1 = r0_2.xwy * float3(0.5, 0.5, -0.5);\n}'
        vulkan = 'gl_Position = r1;\nr2.xyz = r1.xwy * float3(0.5, 0.5, -0.5);'
        opengl = 'gl_Position = u_xlat0;\nu_xlat1.xyz = u_xlat0.xyw * float3(0.5, 0.5, 0.5);'
        screen = 'gl_Position = r1;\nr3.x = r1.y * _ProjectionParams.x;\nr3.w = r3.x * 0.5;\nr3.xz = r1.xw * float2(0.5, 0.5);'        # ComputeScreenPos
        reused = 'gl_Position = u_xlat0;\n\tu_xlat0.y = u_xlat0.y * _ProjectionParams.x;\n\tu_xlat1.xzw = u_xlat0.xwy * float3(0.5, 0.5, 0.5);'
        self.assertFalse(gl_depth.fixed_direction(reused, True))
        shared = 'gl_Position = r3;\nr4.xz = r3.xw * ((float2)0.5);\nout_TEXCOORD1.xy = (r3.xy * float2(0.5, -0.5)) + r4.zz;'          # w * 0.5 made once for both
        self.assertTrue(gl_depth.fixed_direction(shared, False))
        self.assertTrue(gl_depth.fixed_direction('o0 = r1;\no2.xy = mad(r1.xy, float2(0.5, -0.5), r2.yy);'.replace('o0 = r1;', 'out float4 _o0xyzw : SV_POSITION0\no0 = r1;'), False))
        self.assertTrue(gl_depth.fixed_direction(direct3d, False) and gl_depth.fixed_direction(vulkan, False) and gl_depth.fixed_direction(opengl, True))
        self.assertFalse(gl_depth.fixed_direction(screen, False) or gl_depth.fixed_direction(screen, True) or gl_depth.fixed_direction(opengl, False))
        self.assertTrue(gl_depth.fixed_direction('uint m0 : SV_VertexID;\nfloat2 m1 : TEXCOORD0;', False))
        self.assertFalse(gl_depth.fixed_direction('float4 m0 : POSITION0;\nuint m1 : SV_VertexID;\nfloat2 m2 : TEXCOORD0;', False))   # a mesh's own
        self.assertFalse(gl_depth.fixed_direction('StructuredBuffer<X> p;\nuint m0 : SV_VertexID;\nfloat2 m1 : TEXCOORD0;', False))

    def test_an_argument_that_is_no_number_takes_its_components_and_costs_nothing(self):
        for text, named in (('float2(0.5, r9.x)', False), ('float3(r9.xy, -0.5)', True), ('float3(-0.5, r9.xy)', False), ('float3(r9.x, 0.5, -0.5)', True), ('float3(0.5, 0.5, _Strength)', False)):
            self.assertEqual(bool(gl_depth.fixed_direction(f'gl_Position = r1;\nr2.xyz = r1.xwy * {text};', False)), named, text)


class Loops(unittest.TestCase):
    def test_a_continue_at_the_end_of_a_turn_goes_and_others_stay(self):
        text = '\n'.join(['while (true)', '{', 'if (a)', '{', 'x = 1;', 'continue;', '}', 'else', '{', 'if (b)', '{', 'continue;', '}', 'y = 2;', 'continue;', '}', '}',
                          'while (true)', '{', 'switch (c)', '{', 'case 0:', '{', 'continue;', '}', '}', '}'])
        out = cross.plain_loops(text).split('\n')
        self.assertEqual(out.count('continue;'), 2)                  # the one before `y = 2;` and the one inside the switch
        self.assertEqual(out[out.index('if (b)') + 2], 'continue;')


class PrecisionNamed(unittest.TestCase):
    def test_a_relaxed_result_that_comes_out_at_full_precision_is_noted(self):
        program = types.SimpleNamespace(decor={9: {0: []}}, pending={}, narrow=set(), constant=set(), widened=False, operands=[8], val={8: cross.E('a', cross.num('float')), 9: cross.E('a * a', cross.num('float'))})
        spirv.Vulkan.precision(program, 9, 133)
        self.assertTrue(program.widened)
        low = cross.replace(cross.num('float'), low='min16float')
        program.widened, program.val[8] = False, cross.E('a', low)
        spirv.Vulkan.precision(program, 9, 133)                  # HLSL computes this at reduced precision by itself
        self.assertEqual((program.widened, 9 in program.narrow), (False, True))


def run(text, given):
    """What a recovered kernel stores, by place, when `given` is in its input: a runner for the statements and the unsigned
    arithmetic that `spirv_samples.TURNS` needs. A `continue` inside a `switch` is an error, as it is in HLSL."""
    lines = [x.strip() for x in text[text.index('void gl_main()'):text.index('[numthreads')].split('\n')[1:] if x.strip()]
    lines = [x for x in lines if x != '[loop]' and not re.fullmatch(r'(static )?\w+ \w+;', x)]
    out, at = [], 0

    def value(e):
        e = re.sub(r'\basint\(', '(', re.sub(r'\b(\d+)u\b', r'\1', e)).replace('&&', ' and ').replace('||', ' or ')
        return re.sub(r'In\[0\]\.value\[(\d+)\]', r'given[\1]', re.sub(r'!(?!=)', ' not ', e)).strip()

    def block(depth, inside):
        nonlocal at
        assert lines[at] == '{', lines[at]
        at += 1
        out.append(' ' * depth + 'pass')
        while lines[at] != '}':
            statement(depth, inside)
        at += 1

    def statement(depth, inside):
        nonlocal at
        x, pad = lines[at], ' ' * depth
        at += 1
        if m := re.fullmatch(r'(if|while) \((.*)\)', x):
            out.append(f'{pad}{m[1]} {value(m[2])}:')
            block(depth + 1, 'while' if m[1] == 'while' else inside)
        elif x == 'else':
            out.append(f'{pad}else:')
            block(depth + 1, inside)
        elif m := re.fullmatch(r'switch \((.*)\)', x):
            out.extend([f'{pad}chosen = {value(m[1])}', f'{pad}while True:', f'{pad} if False:', f'{pad}  pass'])
            at += 1
            while lines[at] != '}':
                labels = []
                while y := re.fullmatch(r'case (-?\d+):|(default):', lines[at]):
                    labels.append('True' if y[2] else f'chosen == {y[1]}')
                    at += 1
                out.append(f'{pad} elif {" or ".join(labels)}:')
                block(depth + 2, 'switch')
                assert out[-1].strip() == 'break' or 'if' in out[-2], 'a case that falls through'
            at += 1
            out.append(f'{pad} break')
        elif m := re.fullmatch(r'(\w+) = (.*);', x):
            out.append(f'{pad}{m[1]} = ({value(m[2])}) & 0xffffffff')
        elif m := re.fullmatch(r'Out\[0\](?:\.value\[(\d+)\])? = (.*);', x):
            out.append(f'{pad}stored[{m[1] or 0}] = ({value(m[2])}) & 0xffffffff')
        else:
            assert x in ('break;', 'continue;') and (x, inside) != ('continue;', 'switch'), x
            out.append(pad + x[:-1])
    block(0, '')
    stored = {}
    exec('\n'.join(out), {'given': given, 'stored': stored, 'true': True, 'false': False})
    return [stored[k] for k in sorted(stored)]


def turns(x, y):
    """What `TURNS_SOURCE` computes."""
    a, b = sum(i for i in range(8) if i & 3 != 2), 1
    for i in range(9):
        if i & 3 == 0 and a == 20:
            continue
        b = b * 3 if i & 3 == 1 else b + i if i & 3 > 1 and b <= 500 else b
        a ^= b
    while y:
        x, y = y, x % y
    i = 0
    while True:
        i += 1
        t = i * x
        if t > 30:
            break
        if t & 1 == 0:
            continue
        b += t
        if i == 9:
            break
    return [a, b, x, i, t]


def record():
    """The names Unity keeps of the programs in spirv_samples.py."""
    out = us.Parameters()
    look = out.buffers['Look'] = us.ConstantBuffer('Look', 32)
    look.params = {n: us.Param(name=n, offset=at, kind=kind, rows=1, cols=4, array=0, matrix=False) for n, at, kind in (('_Tone', 0, 'float'), ('_Steps', 16, 'int'))}
    out.bindings['Look'], out.buffers_srv['In'], out.uavs['Out'] = 2, 0, 1
    return out


def vulkan(code):
    return spirv.Vulkan(list(struct.unpack(f'<{len(code) // 4}I', code)), spirv.Names(record())).finish()


class Turns(unittest.TestCase):
    """Loops whose turns end early, counters that count on, and values handed from block to block."""

    def test_the_recovered_program_computes_the_same(self):
        for name, text in (('Vulkan', vulkan(spirv_samples.TURNS)), ('optimized', vulkan(spirv_samples.TURNS_OPTIMIZED))):
            for given in ([12, 18], [35, 14], [7, 0], [30, 31]):
                self.assertEqual(run(text, given), turns(*given), (name, given))

    def test_a_loop_of_one_block_ends(self):
        # block 10 is the loop's first, last and only one: it adds 1 to a value of its own until that is 5
        module = assembled((15, 5, 1, *string('main'), 30), (16, 1, 17, 1, 1, 1), (71, 30, 34, 0), (71, 30, 33, 1), (71, 32, 3), (72, 32, 0, 35, 0), (71, 33, 6, 4), (72, 34, 0, 35, 0), (71, 35, 6, 4),
                           (19, 2), (33, 3, 2), (21, 4, 32, 0), (20, 5), (43, 4, 6, 0), (43, 4, 7, 1), (43, 4, 8, 5), (28, 35, 4, 7), (30, 34, 35), (29, 33, 34), (30, 32, 33), (32, 31, 2, 32), (59, 31, 30, 2),
                           (32, 36, 2, 4), (54, 2, 1, 0, 3), (248, 9), (249, 10), (248, 10), (245, 4, 11, 6, 9, 12, 10), (128, 4, 12, 11, 7), (176, 5, 13, 12, 8), (246, 14, 10, 0), (250, 13, 10, 14),
                           (248, 14), (65, 36, 15, 30, 6, 6, 6, 6), (62, 15, 12), (253,), (56,))
        self.assertEqual(run(spirv.Vulkan(module, spirv.Names(record())).finish(), []), [5])

    def test_what_a_comparison_says_of_no_number(self):
        for op, wanted in ((184, 'a < b'), (185, '!(a >= b)'), (187, '!(a <= b)'), (189, '!(a > b)'), (191, '!(a < b)'), (183, 'a != b'), (181, '!(a < b || a > b)')):
            given = []
            program = types.SimpleNamespace(typed=lambda t: cross.num('bool'), use=lambda x: cross.E(x, cross.num('float')), give=lambda i, e, simple=False: given.append(e.text), val={}, decor={}, narrow=set(), pending={})
            program.apart = lambda x, y: spirv.Vulkan.apart(program, x, y)
            program.cast = lambda e, base: e
            program.sided = lambda *a: a[0]
            spirv.Vulkan.instruction(program, op, [1, 2, 'a', 'b'])
            self.assertEqual(given, [wanted])


class Lookups(unittest.TestCase):
    def fragment(self, call, kind='sampler2D'):
        return cross.opengl('#ifdef FRAGMENT\n#version 420\nuniform ' + kind + ' _Tex;\nlayout(location = 0) in vec4 uv;\nlayout(location = 0) out vec4 SV_Target0;\n'
                            f'void main()\n{{\n    SV_Target0 = vec4({call});\n    return;\n}}\n#endif\n')['fragment'].finish()

    def test_an_offset_stands_before_the_bias(self):
        for call, wanted in (('textureOffset(_Tex, uv.xy, ivec2(1, -2), uv.w)', '_Tex.SampleBias(sampler_Tex, uv.xy, uv.w, int2(1, -2))'), ('textureOffset(_Tex, uv.xy, ivec2(1, -2))', '_Tex.Sample(sampler_Tex, uv.xy, int2(1, -2))'),
                             ('textureLodOffset(_Tex, uv.xy, 2.0, ivec2(3, 1))', '_Tex.SampleLevel(sampler_Tex, uv.xy, 2.0, int2(3, 1))')):
            self.assertIn(wanted, self.fragment(call).replace('in_uv', 'uv'))

    def test_early_depth_tests_stay(self):
        wanted = '[earlydepthstencil]\nStageOut frag('
        text = GLSL.replace('#ifdef FRAGMENT\n#version 310 es\n', '#ifdef FRAGMENT\n#version 310 es\nlayout(early_fragment_tests) in;\n')
        self.assertIn(wanted, cross.opengl(text)['fragment'].finish())
        self.assertNotIn('earlydepth', cross.opengl(GLSL)['fragment'].finish())
        for mark in ('[[early_fragment_tests]]\nfragment ', 'fragment [[early_fragment_tests]] '):
            self.assertIn(wanted, cross.Metal(METAL.replace('fragment ', mark), 'fragment').finish())
        module = assembled((15, 4, 1, *string('main'), 9), (16, 1, 7), (16, 1, 9), (19, 2), (33, 3, 2), (22, 5, 32), (23, 6, 5, 4), (32, 7, 3, 6), (59, 7, 9, 3), (71, 9, 30, 0), (43, 5, 8, 0), (44, 6, 10, 8, 8, 8, 8),
                           (54, 2, 1, 0, 3), (248, 11), (62, 9, 10), (253,), (56,))
        self.assertIn(wanted, spirv.Vulkan(module, spirv.Names(us.Parameters())).finish())

    def test_a_shadow_in_another_level_is_refused(self):
        for zero in ('textureLod(_Tex, uv.xyz, 0.0)', 'textureGrad(_Tex, uv.xyz, vec2(0.0), vec2(0.0, 0.0))'):
            self.assertIn('SampleCmpLevelZero(', self.fragment(zero, 'sampler2DShadow'))
        for call in ('textureLod(_Tex, uv.xyz, 1.0)', 'textureGrad(_Tex, uv.xyz, uv.xy, vec2(0.0))', 'texture(_Tex, uv.xyz, 0.5)'):
            with self.assertRaisesRegex(cross.Unsupported, 'shadow'):
                self.fragment(call, 'sampler2DShadow')


class Values(unittest.TestCase):
    """What HLSL sees otherwise than GLSL and SPIR-V: `asuint` takes no reduced precision, `sign` is an integer, `firstbithigh`
    has no sign, `mod` is no function."""

    def test_vulkan(self):
        text = vulkan(spirv_samples.VALUES)
        self.assertRegex(text, r'static const uint4 r\d\[2\] = \{uint4\(.*\)\};\n')                  # read for its bits: the whole statement is still one
        self.assertRegex(text, r'\n\tfloat r\d\[3\];\n')                                         # an element of this one is written: no constant
        for line in (r' = asuint\(\(float\)sign\(_Tone\.y\)\);', r' = asuint\(\(float\)\(r\d\.x \* 1\.3\)\);', r' = asuint\(\(float\)r\d\.y\);',
                     r'\(asint\(firstbithigh\(asint\(In\[0\]\.value\[4\]\)\)\) < i\d\.x\)', r'\nfloat2 gl_mod\(float2 a, float2 b\)', r' = gl_mod\(asfloat\(r\d\.xy\), _Tone\.xy\);'):
            self.assertRegex(text, line)

    def test_opengl(self):
        text = cross.opengl(spirv_samples.VALUES_SOURCE)['compute'].finish()
        for line in ('u_xlat0.y = asuint((float)sign(_Tone.y));', 'u_xlat0.z = asuint((float)(u_xlat16_2.x * 1.3));', '= asuint((float)u_xlat16_2.y);',
                     '((int)firstbithigh((int)In[0].value[4])) < u_xlati3.x', 'u_xlat1 = gl_mod(asfloat(u_xlat0.xy), _Tone.xy);'):
            self.assertIn(line, text)
        self.assertNotIn('gl_full', text)

    def test_the_mark_of_a_wider_value_stays_only_where_its_bits_are_read(self):
        for text, plain in (('a = asuint(gl_full2(b.xy));', 'a = asuint((float2)b.xy);'), ('a = gl_full1(b + c);', 'a = b + c;'), ('a = d * gl_full1(b + c);', 'a = d * (b + c);'),
                            ('a = c ? gl_full1(b) : d;', 'a = c ? b : d;'), ('a = max(gl_full1(b + c), d);', 'a = max(b + c, d);'), ('a = asuint(gl_full1(sign(b)));', 'a = asuint((float)sign(b));')):
            self.assertEqual(cross.without_marks(text), plain)

    def test_a_selection_of_both_precisions_says_so(self):
        low = cross.E('l * 1.3', cross.replace(cross.num('float'), thin=True), False)
        self.assertEqual(cross.chosen(cross.E('c', cross.num('bool')), low, cross.E('f', cross.num('float'))).text, 'c ? gl_full1(l * 1.3) : f')

    def test_an_empty_array_is_made_of_zeros(self):
        zero = spirv.Vulkan.zero
        self.assertEqual(zero(types.SimpleNamespace(zero=lambda t: zero(None, t)), cross.T('float', 2, (2,))).text, '{(float2)0.0, (float2)0.0}')


if __name__ == '__main__':
    unittest.main()
