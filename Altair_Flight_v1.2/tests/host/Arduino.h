#pragma once
#include <stdint.h>
#include <stddef.h>
#define F(s) s
// Header-only host test substitute. Not an Arduino core or hardware simulator.
class Print {public: template<class T> void print(T){} template<class T> void print(T,int){} template<class T> void println(T){} };
