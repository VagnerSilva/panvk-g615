#include <dlfcn.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <vulkan/vulkan.h>

static void *icd_handle;
static PFN_vkGetInstanceProcAddr icd_get_instance_proc_addr;
static pthread_once_t load_icd_once = PTHREAD_ONCE_INIT;

typedef VkResult (*PFN_vkIcdNegotiateLoaderInterfaceVersion)(uint32_t *);

static void
load_icd(void)
{
   const char *path = getenv("PANVK_CTS_ICD");

   if (!path || !path[0]) {
      fprintf(stderr, "PANVK_CTS_ICD is not set\n");
      return;
   }

   icd_handle = dlopen(path, RTLD_NOW | RTLD_LOCAL);
   if (!icd_handle) {
      fprintf(stderr, "failed to load PanVK ICD: %s\n", dlerror());
      return;
   }

   PFN_vkIcdNegotiateLoaderInterfaceVersion negotiate =
      (PFN_vkIcdNegotiateLoaderInterfaceVersion)dlsym(
         icd_handle, "vk_icdNegotiateLoaderICDInterfaceVersion");
   if (!negotiate) {
      fprintf(stderr, "PanVK ICD has no loader-interface negotiation entrypoint\n");
      dlclose(icd_handle);
      icd_handle = NULL;
      return;
   }
   uint32_t interface_version = 5;
   VkResult result = negotiate(&interface_version);
   if (result != VK_SUCCESS) {
      fprintf(stderr, "PanVK ICD loader-interface negotiation failed: %d\n",
              result);
      dlclose(icd_handle);
      icd_handle = NULL;
      return;
   }

   icd_get_instance_proc_addr =
      (PFN_vkGetInstanceProcAddr)dlsym(icd_handle,
                                       "vk_icdGetInstanceProcAddr");
   if (!icd_get_instance_proc_addr) {
      fprintf(stderr, "PanVK ICD has no vk_icdGetInstanceProcAddr\n");
      dlclose(icd_handle);
      icd_handle = NULL;
   }
}

VKAPI_ATTR PFN_vkVoidFunction VKAPI_CALL
vkGetInstanceProcAddr(VkInstance instance, const char *name)
{
   pthread_once(&load_icd_once, load_icd);
   return icd_get_instance_proc_addr
             ? icd_get_instance_proc_addr(instance, name)
             : NULL;
}
