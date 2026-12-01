if(NOT WIN32 OR AIR_DESKTOP)
  message(FATAL_ERROR "Genesis Windows requires the native Win32/Direct2D host; GTK is forbidden")
endif()
# The audio device is AIR's std.media.pcm_output provider: the SDK build defines the
# air_pcm_output target (toolkits/pcm-output, air-pcm-output.dll, waveOut).
if(NOT TARGET air_pcm_output)
  message(FATAL_ERROR "[GA_SDK_PCM_OUTPUT] The AIR SDK has no toolkits/pcm-output provider")
endif()
