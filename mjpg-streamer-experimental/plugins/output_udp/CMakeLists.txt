
MJPG_STREAMER_PLUGIN_OPTION(output_udp "UDP-triggered snapshot plugin")
MJPG_STREAMER_PLUGIN_COMPILE(output_udp output_udp.c)

if(PLUGIN_OUTPUT_UDP)
    target_link_libraries(output_udp pthread)
endif()
