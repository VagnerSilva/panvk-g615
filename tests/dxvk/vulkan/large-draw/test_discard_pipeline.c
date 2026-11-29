#define main large_draw_application_main
#include "large_draw.c"
#undef main

static VkShaderStageFlags expected_stages;
static uint32_t expected_count;

static VkResult VKAPI_CALL
mock_create_shader(VkDevice device, const VkShaderModuleCreateInfo *info,
                   const VkAllocationCallbacks *allocator,
                   VkShaderModule *module)
{
   (void)device;
   (void)info;
   (void)allocator;
   *module = (VkShaderModule)(uintptr_t)1;
   return VK_SUCCESS;
}

static VkResult VKAPI_CALL
mock_create_pipeline(VkDevice device, VkPipelineCache cache, uint32_t count,
                     const VkGraphicsPipelineCreateInfo *info,
                     const VkAllocationCallbacks *allocator,
                     VkPipeline *pipeline)
{
   (void)device;
   (void)cache;
   (void)allocator;
   VkShaderStageFlags stages = 0;

   if (count != 1 || !info->pRasterizationState ||
       !info->pRasterizationState->rasterizerDiscardEnable ||
       info->stageCount != expected_count)
      return VK_ERROR_VALIDATION_FAILED_EXT;

   for (uint32_t i = 0; i < info->stageCount; i++) {
      if (stages & info->pStages[i].stage)
         return VK_ERROR_VALIDATION_FAILED_EXT;
      stages |= info->pStages[i].stage;
   }
   if (stages != expected_stages)
      return VK_ERROR_VALIDATION_FAILED_EXT;

   *pipeline = (VkPipeline)(uintptr_t)1;
   return VK_SUCCESS;
}

int
main(void)
{
   vkCreateShaderModule = mock_create_shader;
   vkCreateGraphicsPipelines = mock_create_pipeline;

   struct dx7 t = {0};
   struct pipe_desc desc = {
      .vs = vs_feed, .vs_size = sizeof(vs_feed),
      .topology = VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST,
   };
   expected_stages = VK_SHADER_STAGE_VERTEX_BIT;
   expected_count = 1;
   make_pipe(&t, &desc);

   desc.gs = gs_capture;
   desc.gs_size = sizeof(gs_capture);
   expected_stages |= VK_SHADER_STAGE_GEOMETRY_BIT;
   expected_count++;
   make_pipe(&t, &desc);

   desc.tcs = tcs_levels;
   desc.tcs_size = sizeof(tcs_levels);
   desc.tes = tes_capture;
   desc.tes_size = sizeof(tes_capture);
   desc.topology = VK_PRIMITIVE_TOPOLOGY_PATCH_LIST;
   expected_stages |= VK_SHADER_STAGE_TESSELLATION_CONTROL_BIT |
                      VK_SHADER_STAGE_TESSELLATION_EVALUATION_BIT;
   expected_count += 2;
   make_pipe(&t, &desc);

   puts("PASS discard pipeline stage cases=3");
   return 0;
}
