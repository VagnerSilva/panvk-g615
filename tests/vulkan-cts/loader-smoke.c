#include <dlfcn.h>
#include <stdio.h>
#include <vulkan/vulkan.h>

int
main(int argc, char **argv)
{
   if (argc != 2) {
      fprintf(stderr, "usage: loader-smoke <vulkan-library-path>\n");
      return 2;
   }

   void *library = dlopen(argv[1], RTLD_NOW | RTLD_LOCAL);
   if (!library) {
      fprintf(stderr, "failed to load Vulkan library: %s\n", dlerror());
      return 1;
   }
   PFN_vkGetInstanceProcAddr get_instance_proc_addr =
      (PFN_vkGetInstanceProcAddr)dlsym(library, "vkGetInstanceProcAddr");
   if (!get_instance_proc_addr) {
      fprintf(stderr, "vkGetInstanceProcAddr unavailable from Vulkan library\n");
      return 1;
   }

   PFN_vkCreateInstance create_instance =
      (PFN_vkCreateInstance)get_instance_proc_addr(NULL, "vkCreateInstance");
   if (!create_instance) {
      fprintf(stderr, "vkCreateInstance unavailable through Vulkan loader\n");
      return 1;
   }

   VkApplicationInfo app = {
      .sType = VK_STRUCTURE_TYPE_APPLICATION_INFO,
      .apiVersion = VK_API_VERSION_1_3,
   };
   VkInstanceCreateInfo create_info = {
      .sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO,
      .pApplicationInfo = &app,
   };
   VkInstance instance;
   VkResult result = create_instance(&create_info, NULL, &instance);
   if (result != VK_SUCCESS) {
      fprintf(stderr, "vkCreateInstance failed: %d\n", result);
      return 1;
   }

   PFN_vkEnumeratePhysicalDevices enumerate_devices =
      (PFN_vkEnumeratePhysicalDevices)get_instance_proc_addr(
         instance, "vkEnumeratePhysicalDevices");
   uint32_t count = 0;
   result = enumerate_devices(instance, &count, NULL);
   if (result != VK_SUCCESS || count != 1) {
      fprintf(stderr, "unexpected physical-device count=%u result=%d\n",
              count, result);
      return 1;
   }

   printf("CTS-LOADER-PASS: direct PanVK GIPA, devices=%u\n", count);
   return 0;
}
