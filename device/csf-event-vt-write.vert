#version 450

layout(set = 0, binding = 0, std430) writeonly buffer Words {
    uint values[];
} data;

void main()
{
    data.values[gl_VertexIndex] = 0;
    gl_Position = vec4(0.0, 0.0, 0.5, 1.0);
    gl_PointSize = 1.0;
}
