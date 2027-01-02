// What the Swift code calls: Python (ios/app) and the programs inside the app.
#ifndef ORBIDA_CORE_H
#define ORBIDA_CORE_H

// Starts Python from the app's resource folder. Returns NULL, or what went wrong (free it).
char *orbida_start(const char *resources);
// Sends one JSON request to orbida_ios.api and returns its JSON answer (free it).
char *orbida_call(const char *request);

#endif
