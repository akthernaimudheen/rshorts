// shadcn/ui composition adapted for this React/CSS workspace.
// Reference: https://21st.dev/@shadcn/components/tabs/with-card
// MIT notices: dashboard/public/ui-licenses.txt
import { forwardRef } from 'react';
import { Slot } from '@radix-ui/react-slot';
import * as TabsPrimitive from '@radix-ui/react-tabs';

export const Button = forwardRef(function Button({ asChild = false, className = '', type = 'button', ...props }, ref) {
  const Component = asChild ? Slot : 'button';
  return <Component ref={ref} {...(!asChild && { type })} className={`ui-button ${className}`} {...props} />;
});

export const Tabs = TabsPrimitive.Root;
export const TabsList = forwardRef(function TabsList({ className = '', ...props }, ref) {
  return <TabsPrimitive.List ref={ref} className={`ui-tabs-list ${className}`} {...props} />;
});
export const TabsTrigger = forwardRef(function TabsTrigger({ className = '', ...props }, ref) {
  return <TabsPrimitive.Trigger ref={ref} className={`ui-tabs-trigger ${className}`} {...props} />;
});
export const TabsContent = forwardRef(function TabsContent({ className = '', ...props }, ref) {
  return <TabsPrimitive.Content ref={ref} className={`ui-tabs-content ${className}`} {...props} />;
});
